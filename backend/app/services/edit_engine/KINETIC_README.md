# Kinetic typography style (from Video-73899)

Copy these files into your existing edit_engine folder (learn.py replaces the old one).
It needs u2net_human_seg.onnx and face_landmarker.task there, as before.

    pip install opencv-python numpy pillow onnxruntime mediapipe sherpa-onnx    (ffmpeg on PATH)

Talking video:   python kinetic.py talk.mp4 out.mp4
Music only:      python kinetic.py beach.mp4 out.mp4 --script beach_lines.txt
End card:        --brand "NAME" --tagline "..."
Colour:          --accent "#FF3D7F"

The first talking video downloads a speech model (about 110 MB). No Gemini is used.
English / Latin text only. Check the "heard:" line: a misheard word appears on screen as heard.
To correct words, copy that line into a script file and run with --script.

Not reproduced: brand logo cards (text cards instead), the dotted beam, the face-slice tiles,
the animated logo ending (a simple text end card instead).
