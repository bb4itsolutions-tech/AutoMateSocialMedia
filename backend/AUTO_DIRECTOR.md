# Auto Director for Instagram

Auto Director runs in the Instagram Studio upload path and the Instagram scheduling path when editing is enabled and the selected style is `auto_director`. It keeps the existing source timeline and song. Changing an edit does not change the publication time.

## Choosing shots

- Local pose and face measurements estimate movement and expressions. A smile can coincide with a walk or a turn. Limited tracking, exercise, very short clips and frequent source cuts favor full-frame footage.
- The audio scan estimates the song's feel from tempo, dynamics, spectral balance and transients. It measures energy throughout the song so two sections can have different pacing. The labels are estimates and do not use lyrics.
- The planner scores eligible style combinations, plus up to five matching active Lab profiles. It avoids repeated opening shots, recent effect sequences and overused references using the last 12 successful uploads to the channel. A restricted set of suitable edits can still lead to repetition.
- A failed subject mask or a blank composition switches that shot back to source footage. The renderer checks video timing and compares the compressed audio before accepting the file.

## Connecting retention learning

In **Settings → Channel 1 (Instagram Reels)**, select **Connect YouTube Analytics**. Choose the same YouTube channel used for Instagram uploads. The connected Google project needs the [YouTube Analytics API](https://developers.google.com/youtube/analytics/reference/reports/query) enabled. Analytics credentials are stored separately from upload credentials. Refresh Settings after granting read-only access.

The existing daily learning cycle requests average percentage watched, average view duration and engaged views for the publication date and the following six calendar days, allowing three days for processing. It only queries public videos with a recorded edit for the connected channel. The history file is `data/ig_director_history.json`. Rendering a preview does not add an upload record.

Style scoring uses average percentage watched for similar lengths with the same activity or mood. It needs two styles with at least three eligible videos each, at least 50 engaged views per video and no recorded rendering fallback. More observations increase the weight, up to a fixed limit. This is a comparison of historical outcomes. It cannot establish that the edit caused the audience response.
