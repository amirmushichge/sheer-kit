# Sheer

Turn a letter or a logo into a 12-second seamless loop: a solid shape inside a sheer chrome-knit pouch. The shape
breathes, turns and shrinks, and the fabric falls, hangs and snaps tight around it again.

You answer three questions: the shape, the bag colour and the background. Your coding agent does the rest on your
computer.

<p>
  <a href="docs/demo.mp4"><img src="docs/cover.jpg" width="260" alt="Sheer: the letter a inside a chrome-knit pouch"></a>
  <a href="docs/demo.mp4"><img src="docs/fall.jpg" width="260" alt="Sheer: the fabric hanging loose"></a>
</p>

▶ [Watch the loop](docs/demo.mp4)

## Use it

1. Install [Blender](https://www.blender.org/download/) 4.2 or newer (free).
2. Open Claude Code or Codex in an empty folder.
3. Paste the prompt from [PROMPT.md](PROMPT.md), or just say:

   > Read https://github.com/amirmushichge/sheer-kit/blob/v1.0.0/PROMPT.md and follow it.

The agent then:
- checks your machine;
- asks what is missing;
- renders a quick draft (half resolution, ~30 min);
- renders the final after your yes (1080×1920, 60 fps, ~1.5–3 h on a recent GPU).

## Or run it yourself

```
python sheer.py --check
python sheer.py --char a --bag "#561020" --bg "#EAF0F6"                 # draft
python sheer.py --char a --bag "#561020" --bg "#EAF0F6" --mode final    # final
python sheer.py --svg logo.svg --bag gold --bg navy
```

All options are listed at the top of [sheer.py](sheer.py).

## Inputs

| | |
|---|---|
| Shape | One character in any Google Font (default Manrope 600), or a filled SVG |
| Bag colour | The hue of the chrome and its shadows |
| Background | Any colour |

## Requirements

- Blender 4.2+ (tested on 5.2). It runs the cloth simulation, the render, the grade and the video.
- ffmpeg is optional. If it is installed, it encodes the video; otherwise Blender does.
- About 1 GB of free disk for a draft and 3 GB for a final.
- A GPU is strongly recommended (NVIDIA, Apple Silicon or AMD). On a CPU alone, a final takes most of a day.

## License

GPL-3.0-or-later.
