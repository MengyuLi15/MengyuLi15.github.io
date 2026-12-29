"""Recheck today's papers and recover missed dates by Crossref DOI registration day."""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from datetime import date, datetime, timedelta

import generate_paper_push as daily
import validate_paper_push_dois as check


def windows(start: date, end: date):
    # Bound historical queries so the latest deposits cannot crowd out earlier weeks.
    # Run a separate query for the requested final day.
    yield end, end
    while start < end:
        last = min(start + timedelta(days=18), end - timedelta(days=1))
        yield start, last
        start = last + timedelta(days=1)


def queries(start: date, end: date):
    filters = f"from-created-date:{start},until-created-date:{end},type:journal-article"
    for title in daily.TARGETED_TITLE_TERMS:
        yield {"query.title": title, "filter": filters, "rows": "40"}, False
    for topic in daily.TOPIC_TERMS:
        yield {"query.bibliographic": topic, "filter": filters, "rows": "150"}, False
    limit = int(os.getenv("FOCUSED_TEAM_AUTHOR_LIMIT", "60"))
    authors = daily.rotated_records(daily.focused_team_author_records(), end)
    for author in authors[:limit or None]:
        name = (author.get("name") or "").strip()
        if name:
            yield {
                "query.author": name, "query.bibliographic": daily.focused_team_query_text(),
                "filter": filters, "rows": "16",
            }, True


def registration(item: dict) -> date | None:
    parts = ((item.get("created") or {}).get("date-parts") or [[]])[0]
    if len(parts) < 3:
        return None
    return date(*parts[:3])


def discover(start: date, end: date, seen: set[str]):
    by_day = defaultdict(list)
    for first, last in windows(start, end):
        successful = failed = 0
        processed = set()
        print(f"Checking Crossref registrations from {first} to {last}", flush=True)
        for params, focused in queries(first, last):
            try:
                items = daily.crossref_items(params)
            except (OSError, ValueError, RuntimeError) as error:
                failed += 1
                print(f"::warning::Crossref search failed for {first} to {last}: {error}")
                continue
            successful += 1
            for item in items:
                doi = (item.get("DOI") or "").lower().strip()
                if not doi or doi in seen or doi in processed:
                    continue
                deposited = registration(item)
                if not deposited or not first <= deposited <= last:
                    continue
                processed.add(doi)
                paper = daily.paper_from_crossref_item(item, end, require_focused_team=focused)
                if paper:
                    seen.add(doi)
                    by_day[deposited.isoformat()].append(paper)
        print(f"{first} to {last}: {successful} searches succeeded, {failed} failed, "
              f"{len(processed)} unseen records screened.", flush=True)
        if not successful or (failed and not processed):
            raise RuntimeError(f"No reliable search results for {first} to {last}")
    return by_day


def rank(paper):
    return paper.rank, -paper.score, -daily.published_sort_value(paper.published)


def build_issue(day, current, candidates, limit, retrospective):
    old = daily.saved_papers(current)
    selected = daily.merge_papers(old, sorted(candidates, key=rank), limit)
    if not selected or (len(selected) == len(old) and retrospective):
        return None

    for paper in selected[len(old):]:
        paper.summary_zh = daily.summary_zh(paper.title, paper.abstract, paper.tags)
    block = daily.issue_block(day, selected, retrospective=retrospective)
    parsed = check.parse_papers(block)
    if len(parsed) != len(selected):
        raise ValueError(f"{day}: could not read back the generated papers")
    # Keep existing records intact. New entries must pass the same DOI checks as daily runs.
    approved = []
    for index, (paper, metadata) in enumerate(zip(selected, parsed)):
        errors = check.validate([metadata])
        if errors:
            if index < len(old):
                raise ValueError(f"{day}: failed to revalidate an existing paper: {errors}")
            print(f"::warning::Not including {paper.doi} on {day}: {errors}")
            continue
        approved.append(paper)
    if not approved:
        print(f"::warning::{day}: no new records passed validation. Original entry unchanged.")
        return None
    print(f"{day}: {len(approved)} verified, including {len(old)} retained.", flush=True)
    return daily.issue_block(day, approved, retrospective=retrospective), approved


def write_issues(blocks, updates, last):
    for day, (block, papers) in sorted(updates.items()):
        blocks[day] = block
        daily.write_docx(day, papers, retrospective=day != last)
        daily.update_history(day, papers)
        daily.ensure_page(day)
    ordered = "\n\n".join(blocks[day].rstrip() for day in sorted(blocks, reverse=True))
    daily.DATA_PATH.write_text(ordered + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--max-papers", type=int, default=50)
    args = parser.parse_args()
    if args.start > args.end or args.end > datetime.now(daily.TZ).date() or args.max_papers < 1:
        parser.error("Expected start <= end <= today and a positive daily limit")
    raw = daily.DATA_PATH.read_text(encoding="utf-8-sig")
    blocks = dict(check.issue_blocks(raw))
    if len(blocks) != sum(line.startswith("- date:") for line in raw.splitlines()):
        raise ValueError("Unrecognized or duplicate dates in the archive")
    last = args.end.isoformat()
    found = discover(args.start, args.end, daily.existing_dois())
    found.setdefault(last, [])
    updates = {}
    for day, papers in sorted(found.items(), reverse=True):
        result = build_issue(day, blocks.get(day, ""), papers, args.max_papers, day != last)
        if result:
            updates[day] = result
    if last not in updates:
        raise RuntimeError(f"No verified issue available for {last}. Previous archive preserved.")
    if any(day != last for day in found) and len(updates) == 1:
        raise RuntimeError("No previous day passed DOI checks. Investigate before publishing.")
    write_issues(blocks, updates, last)
    print(f"Rechecked {last} and recovered {len(updates) - int(last in updates)} earlier issues.")
    print(f"Verified {sum(len(row[1]) for row in updates.values())} archived papers.")


if __name__ == "__main__":
    main()
