"""Generate KittenTTS narration aligned to recorded step offsets, then mux
into a narrated .mp4. Steps use 'voice' text; 'hook' captions aren't drawn.
Outputs: vertical 1080x1920 (TikTok) + 16:9 blurred-side-fill variant.
"""
import glob
import json
import os
import subprocess
import wave

import numpy as np

OUT = '/tmp/recordings'
RATE = 24000  # kittentts output sample rate
VOICE = 'expr-voice-3-m'
_model = None


def clip_pcm(text):
    audio = _model.generate(text, voice=VOICE, speed=1.0)
    return (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2').tobytes()


def write_timeline(clips, duration_s, path):
    total = int(duration_s * RATE)
    buf = bytearray(total * 2)
    for t, pcm in clips:
        start = int(t * RATE) * 2
        end = min(start + len(pcm), len(buf))
        buf[start:end] = pcm[:end - start]
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(buf))


def main():
    from kittentts import KittenTTS
    global _model
    _model = KittenTTS()

    steps = json.load(open(os.path.join(OUT, 'steps.json')))
    video = sorted(glob.glob(os.path.join(OUT, '*.webm')), key=os.path.getmtime)[-1]
    duration = float(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
        '-of', 'default=nw=1:nk=1', video]).strip())
    print(f'video {video} — {duration:.1f}s, {len(steps)} steps')

    clips = [(s['t'], clip_pcm(s['voice'])) for s in steps]
    narr = os.path.join(OUT, 'narration.wav')
    write_timeline(clips, duration, narr)

    # 9:16 vertical (TikTok native) — upscale mobile capture
    v_out = os.path.join(OUT, 'tiktok_9x16.mp4')
    subprocess.check_call([
        'ffmpeg', '-y', '-v', 'error', '-i', video, '-i', narr,
        '-vf', 'scale=1080:1920:flags=lanczos',
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
        '-c:a', 'aac', '-shortest', v_out])

    # 16:9 — blurred side-fill
    h_out = os.path.join(OUT, 'tiktok_16x9.mp4')
    subprocess.check_call([
        'ffmpeg', '-y', '-v', 'error', '-i', video, '-i', narr,
        '-filter_complex',
        '[0:v]scale=1920:1080:force_original_aspect_ratio=increase,'
        'crop=1920:1080,gblur=sigma=40[bg];'
        '[0:v]scale=-1:1080[fg];[bg][fg]overlay=(W-w)/2:0',
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
        '-c:a', 'aac', '-shortest', h_out])
    print('vertical:', v_out)
    print('16:9:    ', h_out)


if __name__ == '__main__':
    main()
