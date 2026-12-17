"""Separate, never-used-for-selection inputs for interruptions and early synthesis."""
from __future__ import annotations
import json

import numpy as np
import soundfile as sf

from bench.fixtures import FIXTURES, RATE, VOICES, speak, voiced_bounds
from bench.run import digest

QUESTIONS = [
    ("What time do you open if I want to visit the office in person?", "nine"),
    ("When do you close the front desk for visitors in the evening?", "five"),
    ("What are your opening hours for people who want to come to the office?", "hours"),
    ("When do you open the office for appointments in the morning?", "nine"),
    ("What time do you close if I want to stop by after work today?", "five"),
    ("What are your office hours if I want to come in without an appointment?", "hours"),
    ("What time do you open the front desk for visitors in the morning?", "nine"),
    ("When do you close if I want to pick up my paperwork in person?", "five"),
    ("What time do you close, sorry I meant when do you open?", "nine"),
    ("What time do you open, actually I need to know when you close.", "five"),
    ("What time do you have available for an appointment on Thursday at three?", "slot"),
    ("When do you have time to see me on Thursday at three?", "slot"),
]
INTERRUPT="Sorry, what time do you open?"


def main():
    info={}
    for i,(text,goal) in enumerate([(INTERRUPT,"nine"),*QUESTIONS]):
        name=f"extra-{i:02}" if i else "interrupt"
        voice=VOICES[i%4]
        speed=[165,174,168,156][i%4]
        sound=speak(text,voice,speed)
        sound=sound*(.81/np.max(abs(sound)))
        audio=np.pad(sound,(RATE//5 if i else 0,RATE//4))
        start,end=voiced_bounds(audio)
        path=FIXTURES/(name+".wav")
        sf.write(path,audio,RATE,subtype="PCM_16")
        info[name]=dict(voice=voice,source="macOS say",speed=speed,text=text,goal=goal,rate=RATE,
                        start=start,end=end,gap_ms=0,gap_start=None,history="",sha256=digest(path))
    (FIXTURES/"extra.json").write_text(json.dumps(info,indent=2)+"\n")


if __name__=="__main__":
    main()
