# Event aggregation and suppression

Detectors run every frame; operators want **one line per incident**, not
thousands of rows.

## From frames to events

For each anomaly ID the pipeline keeps a small state machine:

1. **Idle** — intensity below threshold.
2. **Active** — intensity crossed above threshold; record start time and
   build an intensity timeline.
3. **Cooldown** — intensity dropped, but we wait a short grace period in
   case it flickers back (avoids splitting one incident into many).
4. **Closed** — emit a single event with start, end, duration, peak
   intensity, and the calibrated threshold.

Events shorter than a minimum duration are discarded as glitches.

## Why suppression is needed

Some disturbances make other metrics unmeasurable. A HUD resize also moves
the text metric of that same element:

| Root cause | What stays uncounted |
|---|---|
| Flicker | Every other channel (`temporal/flicker`). HUD element events are not counted, because visibility and blink cannot be measured while the picture is flickering. |
| Contrast | HUD channels (`temporal/contrast` suppresses `hud/*`). During a global brightness crush, HUD element events are not counted, for the same reason. |
| Noise burst | The contrast metric may twitch. Noise does not suppress HUD text. |
| HUD resize | Text on that same element (`hud/#/size` → `hud/#/text`). There is no position suppressor. |

Without these rules, operators see duplicate alarms for the same underlying fault.

## Exclusion hierarchy

Configuration maps a **suppressor** pattern to **target** patterns. While
a suppressor is active, matching targets cannot **open** new events.

Patterns look like paths: `temporal/flicker`, `hud/*/text`, `hud/#/size`.

| Marker | Matches | Binding |
|---|---|---|
| `*` | One or more path characters | None — `hud/*/text` is *any* element's text |
| `#` | One path segment (`[^/]+`) | Same-scope — `hud/#/size` → `hud/#/text` only for that element |

So when two HUD elements change in parallel, size on `cam01` does **not**
hide text on `temp22`. `temporal/flicker` suppresses every other channel.
`temporal/contrast` suppresses `hud/*`. Noise does not suppress HUD text.

## Suppression linger

Some metrics (blink toggle rate) use a **sliding window** and react slowly
when a disturbance ends. A suppressor therefore keeps blocking related
targets for a few seconds **after** it subsides, but only if it was a
**sustained** event — brief spikes do not block unrelated follow-up
anomalies.

## Result

Operators get a concise timeline: one flicker event, with every other
channel left uncounted while the picture is flickering, including HUD.
The hierarchy is configurable per deployment without changing detector code.
