# Brief §4 — Speech & document intelligence

Phase 3 got the words out of each source. This phase turns raw content into machine-readable
knowledge:

- transcripts become clean, sentence-level, speaker-aware segments;
- lectures are divided into time-ranged topics;
- PDFs are read as documents (headings, paragraphs, lists, tables, figures, page numbers,
  references) rather than as streams of paragraphs;
- material is chunked by structure and meaning, each chunk carrying the metadata the brief lists.

| Brief item | Where | What it does |
|---|---|---|
| Speech-to-text, timestamp generation | Whisper (Phase 3) | segments with start and end times |
| **Segment detection** | [`companion/transcript.py`](../../companion/transcript.py) | caption and Whisper fragments merged into one segment per sentence or utterance |
| **Speaker information where supported** | `transcript.py` | names from WebVTT voice tags and `NAME:` prefixes; numbered turns from YouTube's `>>` |
| **Transcript normalisation** | `transcript.py` | fillers, stutters, caption tags and spacing cleaned; the original kept as `raw` |
| Topic segments (`00:00–02:15 → Introduction`) | [`companion/chunking.py`](../../companion/chunking.py) | TextTiling over embedding similarity |
| **Headings, paragraphs, tables, lists, figures, page numbers, references** | [`companion/docstructure.py`](../../companion/docstructure.py), [`companion/pdfdoc.py`](../../companion/pdfdoc.py) | layout analysis of every PDF line |
| **Semantic chunking** with metadata | `chunking.py`, used by the RAG service | structural → semantic segmentation → chunks → metadata |

## 1. Speech processing

**Normalisation.** The following are removed, without changing what was said: *um*, *uh*, *er*,
*hmm*; immediate repeats (*"we will we will"*); caption cues (`[Music]`, `♪`); HTML entities
(`&amp;`); and stray spaces before punctuation. Sentences are capitalised. Every changed segment
keeps the original text as `raw`, so normalisation can be audited or undone.

**Segment detection.** A caption line is whatever fits on screen, often half a sentence, and Whisper
cuts where the audio pauses. Consecutive fragments are merged into one segment. A new segment starts:

- at the end of a sentence;
- after a pause of more than 1.5 s;
- at a speaker change;
- once a segment reaches 45 words.

Each merged segment has `start` and `end` (in seconds). A segment that came without an `end` ends
where the next one begins.

**Speakers, where the source supports them:**

| Source | What is recorded |
|---|---|
| WebVTT voice tags `<v Prof. Rao>` | `speaker: "Prof. Rao"` |
| `NAME:` / `Dr Smith:` prefixes in subtitles | `speaker: "Dr Smith"` |
| YouTube `>>` marks | `turn: 3`: the speaker changed, but YouTube doesn't say to whom, so no name is invented |
| Local Whisper | nothing; the lesson says *"not available: local Whisper does not identify speakers"* |

Speaker diarisation would need a separate model, such as pyannote. Its weights are on Hugging
Face, which this network blocks, so it isn't included. That is recorded as a limitation (§5), not
faked.

**Topic segments.** Lectures and other material without headings are divided into topics with time
ranges, for example the sample lecture's `0:00–3:44 Feature & Reinforcement learning` and
`3:44–7:02 Overfitting & Underfitting`. How:

1. The material is cut into blocks of about 40 words.
2. Each block is compared with the next by **cosine similarity of their embeddings** (the project's
   `qwen3-embedding:0.6b`), or of their TF-IDF vectors when no embedding model is running.
3. Boundaries go where the similarity dips deepest (TextTiling depth scores), with about one topic
   per 450 words (≈ 3 minutes of speech), a minimum topic length, and at most 12 topics.

These titles come from the terms each topic defines and its keywords. They are working titles: §5's
chapter generation will have the local model name them.

## 2. Document processing

`pdfdoc.extract` reads every line with its position, font size, and bold/italic (from the font
name). Image objects that cover at least 1.5 % of the page are figures. Ruled tables come from
pdfplumber, which only parses pages that have ruling lines. Scanned pages go through OCR (Phase 3),
with each line's box height standing in for its font size. `docstructure.build` then works on the
whole document:

1. **Page numbers and running headers.** A line in the top or bottom 7.5 % of a page that is a page
   number (`7`, `Page 7`, `7 of 12`, `vii`) is removed and kept as that page's printed label. A
   margin line that repeats on at least half the pages is a running header or footer and is removed.
2. **Tables.** The lines inside a table are replaced by the table itself, with its rows kept. For
   search, the table becomes sentences such as *"Header size: TCP 20 bytes; UDP 8 bytes."*.
3. **Line roles:**
   - caption: `Figure 1: …`, `Table 2 …`;
   - list item: `•`, `-`, `1.`, `a)`, `(iii)`;
   - heading: ≥ 12 % larger than the body text, or bold, short and unpunctuated;
   - body text: everything else.

   The body font size is the character-weighted median across the document.
4. **Blocks.** Body lines form paragraphs until a gap or a font-size change. A list item takes its
   continuation lines. A multi-line heading becomes one heading. A caption attaches to the nearest
   figure or table.
5. **Heading levels.** From the section number when there is one (`2.1` → level 2), otherwise from
   the font size.
6. **Sections and references.** Every block records its section (`s4`), and sections record their
   parent. Blocks under *References / Bibliography / Works cited* become one `reference` segment per
   entry.

On the generated three-page lecture notes ([`tests/sample_docs.py`](../../tests/sample_docs.py)),
this recovers all of it: 6 headings at the right levels with parents, a bulleted and a numbered list,
the 5-row table with its caption, the figure with its caption, 3 references, page labels 1–3, and the
running header *"Computer Networks - Lecture Notes"* removed.

Markdown uploads get the same treatment: `# Heading` lines start sections.

## 3. Semantic chunking

The brief's pipeline, in `chunking.analyse`:

```
Document → structural segmentation → semantic segmentation → chunk creation → metadata attachment
```

- **Structural segmentation.** The document's own sections when it has headings (PDF, Markdown);
  otherwise the topics from §1.
- **Semantic segmentation.** Within a section, a chunk grows block by block. It is cut once it has
  at least 60 words and the next block is a shift in content (similarity below the mean minus half
  a standard deviation), or when it reaches the 180-word target. It never exceeds 300 words, and
  never crosses a section, a topic or a page.
- **Metadata.** Every chunk has `chunk_id`, `document_id`, `lecture_id`, `chapter_id` (the level-1
  section or topic it belongs to), `section_id`, `page_number`, `page_end`, `timestamp_start`,
  `timestamp_end`, `source_type`, `topic`, `loc`, `end_loc` and `words`.

The embedded text is the chunk with its topic in front, so a heading's words help retrieval. The
metadata is stored with each vector (as Qdrant payload, or a JSON column in the SQLite fallback,
which is migrated in place) and is returned with every search hit. Section 6 builds its source
references from it. Every keyword-search fallback uses the same chunker.

The lesson stores what was found in a new `lessons.structure` column (sections or topics with their
spans, the method, chunk count and size). The new **Structure** tab shows it, together with every
passage and its metadata. `GET /api/lessons/{id}/passages` returns the same data.

## 4. Verification

**Automated: 107 tests.** [`tests/test_structure.py`](../../tests/test_structure.py) adds 14:

- normalisation and segment detection;
- speakers only from the source (named tags, `>>` turns, nothing for Whisper);
- VTT voice tags surviving an upload;
- every block type in the generated notes;
- page labels and removed headers;
- lists and captions from synthetic lines;
- Markdown sections;
- PDF chunks following sections, with the full metadata;
- lecture topics with contiguous time ranges, each chunk inside its topic;
- embedding and lexical segmentation, including the fallback when the embedder fails;
- metadata stored in the index and returned by search;
- the sample lesson's topics without an embedder;
- the Phase 3 → 4 database migration;
- the SQLite vector store keeping metadata.

The page-furniture test was confirmed to fail when header removal is switched off.

**Live** (ports 8200–8205, real Whisper, real `qwen3-embedding:0.6b`, Chromium under the real CSP):

| Check | Result |
|---|---|
| Lecture-notes PDF | ready in 18.5 s. The page shows 6 headings, 2 lists, 1 table, 1 figure and 3 references; Source details report the running header and page numbers removed; 6 passages, one per section, with chapter IDs |
| Sample lecture | topics `0:00–3:44` and `3:44–7:02` found by **embedding similarity**; 8 passages of about 132 words, each with timestamps |
| VTT with voice tags | the transcript shows *Prof. Rao* / *Student* turns, and *"um"* removed |
| MP4 through Whisper | ready in 12 s; Source details say that Whisper doesn't identify speakers |
| Phone width | no horizontal scrolling on the Structure tab |

## 5. Limitations

- **No speaker diarisation for Whisper transcripts**, for the reason in §1.
- Two-column PDFs are read in top-to-bottom order across both columns. Paragraphs can interleave
  where the columns' lines align.
- Tables without ruling lines (whitespace-aligned) aren't detected as tables; their text still
  arrives as paragraphs.
- Heading detection needs a size or weight difference. A document whose headings look exactly like
  body text has none, and its sections then come from topic segmentation instead.
- Topic titles here are extractive. §5 replaces them with model-written chapter titles.
