---
layout: archive
title: "Paper Push"
permalink: /activities/paper-push/
author_profile: true
---

{% include base_path %}
{% include paper-push-assets.html %}

## Daily Literature Push

This page archives the daily BGC-Argo, ocean colour, marine heatwave and carbon-pump paper pushes.

<div class="paper-push-system-note">
  {% for issue in site.data.paper_pushes %}
    {% if issue.papers.size > 0 %}
      <strong>Latest issue</strong>
      <a href="{{ base_path }}/activities/paper-push/{{ issue.date }}/">{{ issue.date }}</a>
      · {{ issue.papers | size }} papers
      {% break %}
    {% endif %}
  {% endfor %}
</div>

<div class="paper-push-toolbar">
  <input class="paper-push-input" type="search" placeholder="Search saved papers" data-favorites-filter>
  <button class="paper-push-button" type="button" data-export-favorites>Export saved papers CSV</button>
</div>

<div data-favorites-table></div>

## Dates

<div class="paper-push-date-list">
{% for issue in site.data.paper_pushes %}
  {% if issue.no_update and issue.date >= "2026-12-02" and issue.date <= "2026-12-29" %}
    {% unless interruption_shown %}
      <article class="paper-push-date-item">
        <h3>Archive gap from 2026-11-21 to {{ issue.date }}</h3>
        <p class="paper-push-meta">DOI validation and search errors interrupted updates. The affected dates have no verified reading lists.</p>
      </article>
      {% assign interruption_shown = true %}
    {% endunless %}
    {% continue %}
  {% endif %}
  <article class="paper-push-date-item">
    {% if issue.no_update %}
      <h3>{{ issue.date }}</h3>
    {% else %}
      <h3><a href="{{ base_path }}/activities/paper-push/{{ issue.date }}/">{{ issue.date }}</a></h3>
    {% endif %}
    <p class="paper-push-meta">Run date: {{ issue.generated_at | default: issue.display_date | default: issue.date }}</p>
    {% if issue.no_update %}
      <p class="paper-push-meta">{{ issue.summary_en | default: issue.summary }}</p>
    {% else %}
      <p class="paper-push-meta">Total papers: {{ issue.papers | size }}</p>
    {% endif %}
  </article>
{% endfor %}
</div>

## Collection Growth

<section class="paper-push-cumulative" aria-label="Cumulative included papers over time">
  <div class="paper-push-cumulative-chart" data-paper-push-cumulative-chart>
    {% assign cumulative_papers = 0 %}
    {% assign chart_issues = site.data.paper_pushes | sort: "date" %}
    {% for issue in chart_issues %}
      {% assign issue_paper_count = issue.papers | size %}
      {% assign cumulative_papers = cumulative_papers | plus: issue_paper_count %}
      <span
        data-paper-push-cumulative-point
        data-date="{{ issue.date | escape }}"
        data-time="{{ issue.generated_at | default: issue.display_date | default: issue.date | escape }}"
        data-papers="{{ issue_paper_count }}"
        data-cumulative="{{ cumulative_papers }}"></span>
    {% endfor %}
  </div>
</section>
