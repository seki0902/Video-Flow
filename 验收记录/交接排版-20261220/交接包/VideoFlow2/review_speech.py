"""Read speech locally, compare time-stamped phrases with on-screen text and evidence."""
import re
from difflib import SequenceMatcher
from review_text import norm,signs,find,check

def transcribe(path):
    import numpy as np
    from review_media import run
    from install_speech import model
    raw=run(['-v','error','-i',str(path),'-vn','-t','180','-af','aresample=async=1:first_pts=0','-ar','16000','-ac','1','-f','f32le','-'])
    if raw.returncode or not raw.stdout:raise ValueError('音轨解码失败')
    audio=np.frombuffer(raw.stdout,dtype=np.float32)
    segments,_=model().transcribe(
        audio,language='zh',beam_size=3,temperature=0,condition_on_previous_text=False,no_repeat_ngram_size=6,
        vad_filter=True,vad_parameters={'min_silence_duration_ms':350},
        word_timestamps=True,initial_prompt='简体中文。关键词：报名，申请，简历，面试，实习，学校，材料。')
    phrases=[]
    for segment in segments:
        if (segment.no_speech_prob>.75 or segment.avg_logprob<-1.0 or segment.compression_ratio>2.4
                or len(norm(segment.text))>max(8,14*(segment.end-segment.start))):continue
        words=segment.words or []
        if not words:
            phrases.append(dict(start=round(float(segment.start),2),end=round(float(segment.end),2),text=segment.text.strip()))
        for i,word in enumerate(words):
            if i==0:start=i
            if (i==len(words)-1 or words[i+1].start-word.end>.55 or re.search(r'[。！？，；,;?!]$',word.word.strip())
                    or word.end-words[start].start>6):
                text=''.join(w.word for w in words[start:i+1]).strip()
                if norm(text):
                    phrases.append(dict(start=round(float(words[start].start),2),
                                        end=round(float(word.end),2),text=text))
                start=i+1
    return phrases

def compare(r,phrases,script,proof):
    r['speech']=phrases
    if not phrases:
        check(r,'普通话口播','未识别到可信语句，纯音乐可忽略。','未核验')
        return
    r['metrics']['口播片段']=len(phrases)
    check(r,'普通话口播','本地 Whisper 识别前 180 秒。专名、数字、同音字和背景歌曲可能误识别，建议回听。')
    sources=[('依据',proof),('对照文案',script)]
    frames=[f for f in r['frames'] if f.get('ocr') and 'start' in f and 'end' in f]
    matches=0
    for line in phrases:
        raw=line['text']
        a,b=line['start'],line['end']
        loc=f'{a:.2f}–{b:.2f} 秒'
        concurrent=[f for f in frames if f['start']<b and f['end']>a]
        for key,neg,quote in signs(raw):
            for name,source in sources+[('画面','\n'.join(f['ocr'] for f in concurrent))]:
                candidates=[(v,s) for k,v,s in signs(source) if k[1:]==key[1:] and
                            (not k[0] or not key[0] or k[0]==key[0])]
                if candidates and all(v!=neg for v,_ in candidates):
                    find(r,'口播一致性','VOICE_CONFLICT',loc,
                         f'听到“{quote}”，{name}写的是“{candidates[0][1]}”。',
                         '回听该段并核对时间、对象和报名状态，也可能是语音识别误差。')
                    break
        if re.search('保证录用|保就业|百分之百通过|内部名额|付费内推',raw) and not re.search('不|勿|谨防|警惕|别',raw):
            find(r,'口播措辞','VOICE_CLAIM',loc,'口播可能含承诺或推广用语。','回听“'+raw[:65]+'”，核对范围和来源。')
        text=norm(raw)
        if len(text)<6:continue
        hits=[]
        for f in frames:
            other=norm(f['ocr'])
            n=SequenceMatcher(None,text,other,autojunk=False).find_longest_match().size
            if n>=6 and n>=.74*len(text):hits.append(f)
        if hits:
            matches+=1
            gap,at=min((max(0,f['start']-b,a-f['end']),f['time']) for f in hits)
            if gap>1.2 and len(hits)==1:
                find(r,'口播与画面','VOICE_TIMING',loc,
                     f'“{raw[:55]}”仅在 {at:.2f} 秒的抽样画面匹配，和口播所在时段相距约 {gap:.1f} 秒。',
                     '检查字幕或页面是否提前或滞后。画面切换时间由抽样估算。')
    if script or proof:check(r,'口播与文字依据','按时间和动作比对报名、投递、申请等状态，不能覆盖所有事实。')
    check(r,'口播与画面文字',f'{len(phrases)} 段口播中，{matches} 段在抽样画面有较长连续匹配。只核对这些片段的时段。',
          '已检查' if matches else '未核验')

def inspect(r,path,script,proof):
    if '音频峰值' not in r['metrics']:return
    if float(r['metrics']['音频峰值'].split()[0])<-50:
        check(r,'普通话口播','音量接近静音，跳过识别。','未核验')
        return
    try:compare(r,transcribe(path),script,proof)
    except Exception as exc:
        check(r,'普通话口播','语音识别未完成（'+type(exc).__name__+'），请检查本地语音模型和依赖。','未核验')
