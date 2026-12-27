---
sidebar_label: Image Understanding
sidebar_position: 6
---

# Image Understanding (Vision)

By default only the **text** of a scraped page reaches the report writer, so
figures, charts and diagrams are lost. With the optional vision analyzer, the
most relevant scraped images are sent to a vision-language model (VLM) and a
compact caption/OCR block is injected into the research context, so reports can
reason about visual evidence too.

## How it works

1. The scraper already collects image URLs for every source page.
2. The `VisionAnalyzer` skill ranks and de-duplicates those images, then keeps
   a few per sub-query (`VISION_MAX_IMAGES`, `VISION_MAX_IMAGES_PER_SOURCE`).
3. Each image is downloaded with the same private-address guard as page
   scraping, applied to every redirect. The download stops at the size and time
   limits, and anything that is not a PNG, JPEG, GIF or WebP file is skipped.
   The image is then sent to the VLM through the shared LLM layer, so
   `LLM_TIMEOUT` and cost tracking apply. A failed call is retried once.
4. The VLM returns a caption, any legible text (OCR) and a relevance verdict,
   which the analyzer attaches to the source as `image_captions` and adds
   at the top of the source content as a "Visual evidence" block.
5. That content flows through the normal context compression pipeline, so the
   report writer and the vector store can use it without further changes.

Everything is opt-in and fails open: a slow endpoint, a blocked image or a
malformed answer is logged and skipped, and the standard research flow keeps
working.

## Quick start

### 1. Choose a VLM endpoint

The model must accept image input. Examples:

```bash
# Any provider supported by the shared LLM layer works: VISION_LLM uses the
# same provider:model convention as FAST_LLM / SMART_LLM, so credentials are
# read from that provider's usual environment variable.
export VISION_ENABLED=true
export VISION_LLM=openai:gpt-5.4-mini
# export VISION_LLM=dashscope:qwen-vl-max
# export VISION_LLM=openrouter:qwen/qwen2.5-vl-72b-instruct
# local vLLM endpoint, reached through the openai provider:
# export VISION_LLM=openai:local-qwen-vl
# export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
```

### 2. Run research as usual

```python
import asyncio
from gpt_researcher import GPTResearcher

async def main():
    researcher = GPTResearcher(
        query="How does fenofibrate affect mortality in heart failure trials?",
        report_type="research_report",
    )
    await researcher.conduct_research()
    print(await researcher.write_report())

if __name__ == "__main__":
    asyncio.run(main())
```

When `VISION_ENABLED=true` the research context (and therefore the report)
contains a short visual-evidence block for the pages that carried usable
images.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `VISION_ENABLED` | `false` | Master switch for image understanding. |
| `VISION_LLM` | `openai:gpt-5.4-mini` | Provider:model used for VLM calls, same convention as `FAST_LLM`. |
| `VISION_MAX_IMAGES` | `3` | Images analyzed per sub-query (global cap). `0` = analyze none. |
| `VISION_MAX_IMAGES_PER_SOURCE` | `2` | Images analyzed per scraped page. `0` = analyze none. |
| `VISION_MAX_IMAGE_BYTES` | `8000000` | Streamed downloads abort once the image exceeds this. |
| `VISION_TIMEOUT` | `60.0` | Time limit for downloading one image, in seconds. Model calls use `LLM_TIMEOUT`. |
| `VISION_EMBED_IN_CONTEXT` | `true` | Add captions to the source content; the `image_captions` field is always stored. |

## What gets injected

Each enriched source gains an `image_captions` list and, when
`VISION_EMBED_IN_CONTEXT=true`, a block like:

```text
[Visual evidence from images in this source: machine-written descriptions, unverified]
- [Image description, unverified] Bar chart of 12-month mortality by treatment arm. Visible text: Placebo 12% / Treatment 8%
```

## Notes and limits

- Every analyzed image costs one VLM call. The cap is per sub-query, so a run
  makes up to `VISION_MAX_IMAGES` calls times the number of sub-queries, and
  detailed and deep research run many more sub-queries. Images the VLM marks as
  irrelevant are dropped but still billed.
- The calls are included in `get_costs()`. If a provider reports no token usage,
  each image is estimated at 1,000 tokens.
- The image, the page title and the research question are sent to the provider
  in `VISION_LLM`. The image URL is not.
- Descriptions are untrusted evidence. A page can put misleading text in an
  image, and the model can misread one, so they enter the context as labelled,
  length-limited page text, with the same trust as the page itself.
- Only images found by the scraper are analyzed. PDFs and content returned
  directly by a retriever have none.
- Images that are blocked by hotlink protection or served behind cookies are
  skipped; the page text is still used.
- An explicit `VISION_MAX_IMAGES=0` (or `VISION_MAX_IMAGES_PER_SOURCE=0`) keeps
  the feature configured but analyzes no images: nothing is downloaded and no
  billable VLM call is made.
- OCR quality depends on the VLM; small axis labels may be missed.
- The analyzer will not fetch private or internal addresses unless `ALLOW_PRIVATE_URLS=true`.
