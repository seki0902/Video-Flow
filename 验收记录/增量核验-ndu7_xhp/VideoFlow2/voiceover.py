"""Offline speech. Fit each utterance to its own measured screen interval."""
import os, subprocess, wave, tempfile
from pathlib import Path
import layout
from core import put, digest

def signature():
    model = os.environ.get('FLOW_PIPER_MODEL')
    if model:
        return ['voice-v2',digest(Path(model)), digest(Path(model+'.json'))]
    if os.name=='nt':
        return ['voice-v2','Windows SAPI zh-CN']
    raise ValueError('本地配音需设置 FLOW_PIPER_MODEL 指向中文 Piper 模型。')


def schedule(doc, assets, plan):
    pages = list(layout.compose(doc, assets))
    if not plan:
        for page, entry in zip(pages,doc['pages']):
            title = entry['heading'].replace(' · ','，').replace('\n','，').replace('HRBP','人力资源')
            condition = entry['lines'][1].removeprefix('投递参考：')
            highlight = entry['lines'][2].removeprefix('岗位看点：')
            yield round(page.duration*30), f'{title}。{condition}。{highlight}。请核实开放状态。'
        return
    spans = [0]*len(doc['captions'])
    previous = -1
    for page in pages:
        pos = 0
        for cue, (a,b,_) in zip(page.spec['cues'], page.captions):
            i = cue['index']
            if i not in (previous,previous+1) or i<0 or a!=pos or b<=a:
                raise ValueError('字幕须连续且依次出现。')
            spans[i] += b-a
            pos,previous = b,i
        if pos!=round(page.duration*30):
            raise ValueError('字幕未覆盖页面，请检查时间轴。')
    yield from zip(spans, doc['captions'])


def speak(doc, assets, plan):
    model = os.environ.get('FLOW_PIPER_MODEL')
    if model:
        from piper import PiperVoice
        voice = PiperVoice.load(model)
    cues = list(schedule(doc,assets,plan))
    with tempfile.TemporaryDirectory() as td, wave.open(str(assets/'配音.wav'),'wb') as output:
        output.setparams((1,2,24000,0,'NONE','NONE'))
        raw = Path(td)/'speech.wav'
        for frames, text in cues:
            if model:
                with wave.open(str(raw),'wb') as file:
                    voice.synthesize_wav(text, file)
            else:
                command = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
$v=$s.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
if (!$v) {throw 'Missing zh-CN speech voice'}
$s.SelectVoice($v.VoiceInfo.Name)
$s.SetOutputToWaveFile($env:VF_WAV)
$s.Speak($env:VF_TEXT)
$s.Dispose()"""
                subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                    env=dict(os.environ,VF_TEXT=text,VF_WAV=str(raw)),check=True,timeout=60)
            with wave.open(str(raw)) as wav:
                duration = wav.getnframes()/wav.getframerate()
            speed = max(.90,duration/(frames/30-.11))
            if speed>1.85 or duration<=0:
                raise ValueError('口播过长或无声，请调整页长或精简：'+text)
            data = subprocess.check_output([layout.ff(),'-nostdin','-v','error','-i',str(raw),
                '-af',f'atempo={speed}', '-ar','24000','-ac','1','-f','s16le','-'],timeout=60)
            target = frames*1600
            if not data or len(data)>target:
                raise ValueError('口播与时间轴不符：'+text)
            output.writeframes(data.ljust(target,b'\0'))
    put(assets.parent/'口播.json',[dict(frames=n,text=t) for n,t in cues])
