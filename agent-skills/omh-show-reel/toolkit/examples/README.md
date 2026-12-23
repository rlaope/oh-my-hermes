# Worked local examples

`new_project.py` starts `reel/scenes.js` with one placeholder scene; delete it
before writing the film.
`timing.json` demonstrates explicit multilingual cue IDs without narration. A new
project does not need it: the scaffold writes `script.json`.

Example mix-spec (save beside a rights-cleared `score.wav`):

```json
{"duration":4,"sample_rate":48000,"mode":"music-only","music":{"file":"score.wav","gain_db":-3,"automation":[[0,-6],[1,0],[3,0],[4,-12]]},"sfx":[]}
```

Sound creation/metrics are not hearing or artistic review. These are teaching
fixtures, not completed product execution footage, audience results, or a film.
