# barats in ascii

the barats live wallpaper as a looping ascii animation that fills your whole terminal. 8 seconds, 30fps, loops forever.

```
python3 barats.py
```

just python 3, no installs. it fills whatever size the terminal is when you start it, so maximize the terminal first (and zoom out with cmd + minus for more detail). ctrl+c quits.

if it looks washed out in vs code, add this to your settings.json:

```
"terminal.integrated.minimumContrastRatio": 1
```

options:

- `--style ascii` for colored characters on black instead of the tinted background
- `--fit` to show the whole frame with black bars instead of cropping to fill
- `--colors 256` for mac Terminal.app
- `--once` to play one loop and exit

## converting another video

needs ffmpeg, numpy and pillow:

```
python3 convert.py input.mp4 out.ascv
python3 barats.py out.ascv
```
