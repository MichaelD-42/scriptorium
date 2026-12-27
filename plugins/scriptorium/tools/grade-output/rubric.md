# Extraction Quality Rubric

For each page: open `work/<doc>/pages/page{N}.png` (render it first if it
doesn't exist yet) and compare it against the corresponding section of the
assembled output. Judge against these criteria — this is qualitative,
product-side backpressure, not a checklist a script could run.

For an `image` document there is only ever `page1.png` — the whole input
file — so "the corresponding section of the assembled output" is the whole
document; criterion 7 (images present and captioned, mermaid fidelity) is
squarely in scope since the page's one `image` element *is* the page.

For `--format reqif`/`reqifz`, "the assembled output" is
`output/<doc>/<doc>.reqif`: each extracted element is one `SPEC-OBJECT`,
its text living in either `ReqIF.ChapterName` (headings) or the `ReqIF.Text`
XHTML value (paragraphs/tables/images) — read those as you would the
Markdown/HTML body when applying the criteria below.

## Criteria

1. **Reading order** — does the text flow in the order a human would read
   the page (top-to-bottom, columns handled correctly)?
2. **No dropped text** — is there visible body text on the page that is
   absent from the output? On a `text`-tier PDF page (its page in
   `work/<doc>/elements.json` has `"tier": "text"`) the `text_layer_coverage`
   gate already compared every text-layer word with the output; check this
   criterion there only for text the text layer cannot hold (text inside a
   bitmap). On `ocr`/`vision` pages it is fully yours.
3. **No hallucinated text** — does the output contain text that is not
   actually on the page? (Most likely on OCR/vision-tier pages.)
4. **No duplicated text** — same sentence/paragraph appearing twice
   (a common symptom of a table not being excluded from paragraph text).
5. **Table integrity** — for a data table (rows and columns of values),
   do the row/column counts and cell values in the output match the image?
   A table used only to lay out the page (steps side by side, a picture
   next to its text) is layout, not data: see "Correct by design".
6. **Heading hierarchy** — do heading levels in the output roughly match
   the visual size/weight hierarchy on the page?
7. **Images present and captioned** — does every visible figure/diagram on
   the page have a corresponding `image` element? A caption is only a line
   printed outside the figure that names it ("Abbildung 3: ..."); text
   inside a figure or image is never a caption. When the page prints a
   caption for a figure, the output must carry it verbatim; a missing or
   wrong printed caption is `bad_caption`. A figure with no printed
   caption needs none. The text inside the figure (`figure_text`) is not
   graded with a tag: a gap or a misread label in it is not `bad_caption`,
   at most a note in the reason. If the `image` element has a `mermaid`
   block, does it faithfully represent the diagram's nodes, edges, and
   labels (not just "some diagram exists")? If not, that is `bad_mermaid`.
8. **Paragraphs kept together across pages** — a sentence the page cuts
   off at the bottom and continues at the top of the next page must be one
   element in the output (`pages: [n, n+1]`). If the output breaks it into
   two paragraphs, tag the first page `split_paragraph` and quote the cut
   in the reason. This matters more than any visual arrangement.

## Correct by design — not issues

- **Hidden text** — a blockquote at the end of a page that starts with
  **In the PDF's text layer, not shown on the page:** holds text the PDF
  carries but a clip path keeps off the page (`merge.py` adds it from the
  text layer). It is not on the page image by design: never
  `hallucinated_text`, `duplicated_text` or `wrong_reading_order`, and the
  page's other content is graded as if it were absent.

- **Visual layout is not reproduced** — the output is a linear document.
  Columns, side-by-side boxes, spacing, colours and a layout table's grid
  are not graded. A layout table rendered as a Markdown table, or flattened
  into paragraphs, is correct as long as all its text is there in reading
  order. Only text that is lost, invented, repeated or out of order is an
  issue, plus headings at the wrong level and data tables with wrong cells.

- **Page furniture removed** — a running header, footer, title block, logo
  or page frame that is absent from the output is correct, not
  `dropped_text`. The furniture graphics of page 1 (a logo, a colour box)
  appear once, as bare images at the top of the output; that is correct,
  not `missing_image` on later pages.
- **Side-margin text removed** — a line printed up the left or right page
  margin (document number, legal note) is furniture; its absence is
  correct, not `dropped_text`.
- **TOC pages** — a `role: toc` page whose merged page has
  `skipped: "toc"` and no elements is correct, not `dropped_text`. The
  TOC's structure lives in the headings. A page with `skipped: "blank"`
  and no elements is blank in the source (or only carries furniture).
- **Lists** — list items rendered as a Markdown/HTML list (with indent for
  nested levels) are correct, not `wrong_reading_order`.
- **Joined paragraphs** — a paragraph cut by a page break is joined into
  one element on the first page (`pages: [n, n+1]`) and is absent from
  page `n+1`. That is correct, not `dropped_text` on `n+1` and not
  `duplicated_text`.

## Scoring

You tag; you do not score. A page's score is computed from its distinct
tags (1.0 with none, minus 0.3 per tag, `lib/grades.py`), and the document
score is the average. **Pass threshold: 0.85**, and no page may carry a
blocking tag (`dropped_text`, `hallucinated_text`, `wrong_reading_order`,
`duplicated_text`, `table_corruption`, `wrong_heading_level`,
`missing_image`, `split_paragraph`): those fail the document whatever the
average. `bad_caption` and `bad_mermaid` count through the score only.

## Failure taxonomy

When a page has an issue, tag it with one of:

`dropped_text` · `hallucinated_text` · `wrong_reading_order` ·
`duplicated_text` · `table_corruption` · `missing_image` · `bad_caption` ·
`bad_mermaid` · `wrong_heading_level` · `split_paragraph`

## Output schema — write one shard per page, not a merged report

You are one of possibly several `grader` subagents running in parallel,
each covering a different batch of pages. Don't try to write the whole
document's grade report yourself — write **one shard per page you graded**,
and a deterministic script (`merge_grades.py`) combines every batch's
shards afterward:

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/write_grade_shard.py" \
  --doc <doc-name> --page <page-number> --issues dropped_text,bad_caption \
  --reason "second paragraph under 3.1 missing; Figure 2 caption reads 'Figure 3'"
```

Omit `--issues` (or pass an empty string) when the page is clean. A tag
outside the taxonomy above is refused.
`--reason` is what the next extractor is told verbatim on a retry: name
the exact text, table or figure that is wrong.
`--image-only` says every issue on the page touches an image alone (its
place, a decorative image, its caption, description or figure text, a
copy of body text in any of these) and no body text or table cell is
lost, added or changed; never with `missing_image`. Once no retry is
left, `state.py decide` accepts a document whose flawed pages are all
image-only or tagged only with duplicates, misplacement, a page-break
split or a caption, when gates pass and the score meets the threshold.

The page scores, the document score, pass/fail against the 0.85 threshold
and the blocking-tag rule, and the combined `overall_passed` (gates AND rubric) are computed
by `merge_grades.py` after every grader batch's shards are on disk — you
don't need to (and can't, from inside one batch) compute those yourself.
