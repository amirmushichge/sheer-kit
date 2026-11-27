# Sheer: prompt

Copy everything below the line into Claude Code or Codex, opened in an empty folder. Fill the three lines at the
top, or leave them as they are and the agent will ask you.

---

Make me a "Sheer" loop: my letter or logo inside a sheer chrome-knit pouch that breathes, turns and falls around
it. It is a 12-second seamless vertical video (1080×1920, 60 fps), rendered on my own computer with Blender.

```
SHAPE:       [ONE LETTER / DIGIT / SYMBOL]   or   [ATTACH CUSTOM SVG]
BAG COLOR:   [BAG MATERIAL COLOR]            (hex like #561020, or a word: wine, gold, green, navy, silver...)
BACKGROUND:  [BACKGROUND COLOR]              (hex or a word; default icy #EAF0F6)
```

The engine is one file, `sheer.py`:
https://raw.githubusercontent.com/amirmushichge/sheer-kit/v1.0.0/sheer.py (pinned version `1.0.0`, SHA-256 `48c60589e1ed36de296f049173c8f9e5c59e94d335b6ea834bb02c71cb7a1d4f`).
If `sheer.py` is already in this folder, use that copy.

Work like this. Keep messages short and plain. Ask me only what you cannot find out yourself.

1. **Check the machine, before asking anything else.**
   - Find Blender 4.2 or newer. Look in the usual install folders, on PATH and in `SHEER_BLENDER`. If it is missing,
     tell me in one line to install it from blender.org. Never install anything without my yes.
   - Download `sheer.py` and verify its SHA-256 against the value above. If it does not match, stop and tell me.
   - Run `python sheer.py --check --work <dir>`. It needs only Blender; ffmpeg is optional. It reports Blender, the
     GPU it will render on, ffmpeg, free disk space and time estimates.
   - Pick a work folder with at least 4 GB free. Prefer a big non-system disk if there is one.
2. **Ask me only what is missing**, in one message:
   - the shape;
   - the bag colour;
   - the background colour.

   Show the defaults I can just accept:
   - letter `a`, font Manrope 600;
   - bag wine `#561020`;
   - background `#EAF0F6`.

   If I give a font name, it must be on Google Fonts, or I give you a .ttf/.otf file.

   If I attach an SVG, check that it is one compact, filled shape (no strokes, no text objects, aspect between
   1:2 and 2:1). If it is not, say what to fix.
3. **Make a draft first.** Run this in the background:

   ```
   python sheer.py --char <c> --bag <color> --bg <color> --mode draft --work <dir> --out ./sheer-out
   ```

   Use `--svg <file>` instead of `--char` for a logo. The draft renders at half resolution and 30 fps and takes about 30 min on a GPU. Tell me the estimate, then report each of the 4 steps it prints. Do not poll every few seconds.
4. **Show me the draft** MP4 and its poster, and ask: "Final render, or change something?"
   - In the final, the cloth is simulated on a finer grid, so the folds are richer than in the draft, and the motion
     differs a little.
   - The colours, shape and timing stay the same.
5. **Final** only after my yes: the same command with `--mode final`. It takes about 1.5–3 h on a recent GPU.
   - It renders in chunks and can be resumed: if it stops, run the same command again.
   - Keep the computer awake. Running other GPU-heavy apps at the same time slows it down.
6. **At the end**, tell me where the MP4 is, how long it took and the `loop_error_cm` from the report JSON (under
   ~3 cm is a clean loop).
   - Offer to delete the work folder: it holds a few GB of frames and cache.
   - Delete it only on my yes.

Rules:
- Do not edit `sheer.py` to "improve" it. Only the command-line options above are meant to change.
- If a step fails, read the end of `<work>/<name>/run.log`. Fix only the cause in the environment (path, disk,
  driver), then rerun the same command. Finished steps are reused.
- Never upload my SVG or the render anywhere.
