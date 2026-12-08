---
id: project-funnel
title: Ordered shopping funnel
kind: project_definition
topic: funnel
tags: funnel, shopping funnel, conversion, drop off, drop out, checkout, add to cart, view item, step rate
source_url: TECH_SPEC.md#ordered-shopping-funnel
reviewed: 2026-12-08
---
For each period the funnel starts from each valid session's earliest `session_start`. It then takes the earliest `view_item` strictly after that start, the earliest `add_to_cart` strictly after the view, `begin_checkout` strictly after the cart, and `purchase` strictly after the checkout. Every step must be in the same session and inside the same period. Events with identical timestamps do not advance a session, and events outside the period are ignored. Each session counts once per stage. The answer reports stage counts, step rates (each stage divided by the one before) and cumulative rates (each stage divided by sessions started), and compares the periods in percentage points. A rate with a zero denominator is undefined.
