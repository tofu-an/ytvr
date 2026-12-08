# Spatial feed

A personal feed of fresh spatial YouTube videos (VR180, 360, 3D), with flat video filtered out.

A GitHub Action runs once a day, collects new videos into `docs/data/`, and GitHub Pages serves
`docs/index.html` as the feed. Clicking a video opens it on YouTube.

## How it finds videos

1. **Broad search fan.** A set of deliberately vague queries ("2026", the current month, "VR", "8K"
   and so on), sorted by upload date and limited to the last couple of days. Vague words pull a
   wider slice of YouTube's index than topical keywords do.
2. **Channel tracking.** Every channel that has posted at least one verified spatial video is
   remembered. From then on all of its new uploads are read directly, without search.
3. **Verification.** Each candidate is checked against the video's own metadata. Only 360
   (`projection = 360`) and 3D (`dimension = 3d`) videos are kept. A 3D video that mentions 180 is
   labelled VR180. A video that says VR180 in its title but is not flagged 3D by YouTube is kept
   with a `?` mark.

The feed starts thin and gets more complete as the channel list grows.

## Setup

1. Create a YouTube Data API v3 key in Google Cloud Console
   (APIs & Services > Library > YouTube Data API v3 > Enable, then Credentials > Create credentials > API key).
   Restrict the key to "YouTube Data API v3".
2. In this repository: Settings > Secrets and variables > Actions > New repository secret.
   Name `YT_API_KEY`, value is the key.
3. Actions tab > "Collect spatial videos" > Run workflow. Later runs happen daily on their own.
4. Settings > Pages > Source: "Deploy from a branch", branch `main`, folder `/docs`.

## Tuning

Everything is in `config.json`:

- `queries_3d` run with YouTube's 3D filter. `queries_360` and `queries_text` run without it.
  `{year}`, `{prev_year}` and `{month}` are filled in automatically.
- `search_budget` is the number of search calls per run. The default API quota allows 100 a day.
- `min_duration_sec` drops Shorts-length clips.
- `blocked_channels` (channel IDs) and `blocked_title_words` hide things for every device.
  The "Hide" button on the page only affects the browser it was clicked in.

The "Query stats" button on the page shows what each query brought in on the last run.
A query whose "Unique" column stays at zero adds nothing and can be removed.

## Files

- `collector/collect.py` the collector, Python standard library only
- `docs/index.html` the feed page
- `docs/data/videos.json` the feed, `channels.json` tracked channels, `stats.json` run history,
  `seen.json` rejected candidates (so they are not rechecked), `state.json` last run time
