#!/usr/bin/env python3
"""
镜头检测脚本
使用 FFmpeg 检测视频中的镜头切换点，提取关键帧，生成 recipe.json

用法：
    python3 shot_detect.py <video_path> [output_dir] [threshold]

示例：
    python3 shot_detect.py reference.mp4 ./output 0.3
"""

import subprocess
import json
import os
import sys
from datetime import datetime


def get_video_duration(video_path):
    """获取视频总时长"""
    cmd = [
        'ffprobe', '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        video_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return float(result.stdout.strip())


def detect_shots(video_path, threshold=0.3):
    """
    使用 FFmpeg 检测镜头切换点
    返回：[(start_time, end_time), ...]
    """
    # 获取场景切换时间点
    cmd = [
        'ffmpeg', '-i', video_path,
        '-vf', f"select='gt(scene,{threshold})',showinfo",
        '-vsync', 'vfr',
        '-f', 'null', '-'
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    # 解析输出，提取时间点
    shot_times = [0.0]  # 第一个镜头从 0 开始
    for line in result.stderr.split('\n'):
        if 'pts_time:' in line:
            try:
                time_str = line.split('pts_time:')[1].split()[0]
                shot_times.append(float(time_str))
            except (IndexError, ValueError):
                continue
    
    # 获取视频总时长
    total_duration = get_video_duration(video_path)
    shot_times.append(total_duration)
    
    # 转换为 (start, end) 对
    shots = []
    for i in range(len(shot_times) - 1):
        shots.append((shot_times[i], shot_times[i + 1]))
    
    return shots


def extract_keyframes(video_path, shots, output_dir):
    """为每个镜头提取关键帧（中间帧）"""
    os.makedirs(output_dir, exist_ok=True)
    keyframe_paths = []
    
    for i, (start, end) in enumerate(shots):
        mid_time = (start + end) / 2
        output_path = os.path.join(output_dir, f'shot_{i+1:02d}.jpg')
        
        cmd = [
            'ffmpeg', '-ss', str(mid_time),
            '-i', video_path,
            '-vframes', '1',
            '-q:v', '2',
            output_path,
            '-y'
        ]
        subprocess.run(cmd, capture_output=True)
        
        if os.path.exists(output_path):
            keyframe_paths.append(output_path)
        else:
            keyframe_paths.append(None)
            print(f"⚠️  关键帧提取失败: shot_{i+1:02d}")
    
    return keyframe_paths


def extract_audio(video_path, output_dir):
    """提取音轨"""
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, 'audio_track.mp3')
    
    cmd = [
        'ffmpeg', '-i', video_path,
        '-vn', '-acodec', 'libmp3lame',
        '-q:a', '2',
        output_path,
        '-y'
    ]
    subprocess.run(cmd, capture_output=True)
    
    return output_path if os.path.exists(output_path) else None


def generate_recipe(project_name, video_path, shots, keyframe_paths, 
                    audio_path, threshold, output_dir):
    """生成 recipe.json"""
    total_duration = get_video_duration(video_path)
    
    recipe = {
        "project": project_name,
        "reference": os.path.basename(video_path),
        "total_duration": round(total_duration, 2),
        "total_shots": len(shots),
        "detection_threshold": threshold,
        "shots": [],
        "audio_track": audio_path,
        "created_at": datetime.now().isoformat()
    }
    
    for i, ((start, end), keyframe) in enumerate(zip(shots, keyframe_paths)):
        recipe["shots"].append({
            "id": f"shot_{i+1:02d}",
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": round(end - start, 2),
            "keyframe": keyframe,
            "description": "",
            "has_voiceover": False,
            "notes": ""
        })
    
    recipe_path = os.path.join(output_dir, 'recipe.json')
    with open(recipe_path, 'w', encoding='utf-8') as f:
        json.dump(recipe, f, indent=2, ensure_ascii=False)
    
    return recipe_path


def main():
    if len(sys.argv) < 2:
        print("用法: python3 shot_detect.py <video_path> [output_dir] [threshold]")
        print("示例: python3 shot_detect.py reference.mp4 ./output 0.3")
        sys.exit(1)
    
    video_path = sys.argv[1]
    output_dir = sys.argv[2] if len(sys.argv) > 2 else './output'
    threshold = float(sys.argv[3]) if len(sys.argv) > 3 else 0.3
    
    if not os.path.exists(video_path):
        print(f"❌ 视频文件不存在: {video_path}")
        sys.exit(1)
    
    project_name = os.path.basename(output_dir)
    
    print(f"🎬 开始分析视频: {video_path}")
    print(f"📁 输出目录: {output_dir}")
    print(f"🔧 检测阈值: {threshold}")
    print()
    
    # 1. 检测镜头
    print("🔍 检测镜头切换点...")
    shots = detect_shots(video_path, threshold)
    print(f"   检测到 {len(shots)} 个镜头")
    
    # 2. 提取关键帧
    print("🖼️  提取关键帧...")
    keyframes_dir = os.path.join(output_dir, 'keyframes')
    keyframe_paths = extract_keyframes(video_path, shots, keyframes_dir)
    print(f"   提取了 {len([k for k in keyframe_paths if k])} 个关键帧")
    
    # 3. 提取音轨
    print("🎵 提取音轨...")
    voice_dir = os.path.join(output_dir, 'voice')
    audio_path = extract_audio(video_path, voice_dir)
    print(f"   音轨已保存: {audio_path}")
    
    # 4. 生成 recipe.json
    print("📝 生成 recipe.json...")
    recipe_path = generate_recipe(
        project_name, video_path, shots, keyframe_paths,
        audio_path, threshold, output_dir
    )
    print(f"   recipe.json 已保存: {recipe_path}")
    
    print()
    print("✅ 镜头检测完成!")
    print(f"   总时长: {shots[-1][1]:.2f} 秒")
    print(f"   镜头数量: {len(shots)}")
    print()
    print("📋 下一步：请检查关键帧图片，确认镜头切分是否准确")


if __name__ == '__main__':
    main()
