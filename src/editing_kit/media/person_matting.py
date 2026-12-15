#!/usr/bin/env python3
"""Offline Apple Vision soft person matte, straight-alpha ProRes master and preview."""
import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import tempfile
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

SWIFT = r'''
import Foundation
import Vision
import CoreImage
import CoreVideo

struct MatteError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

func run() throws {
    let args = CommandLine.arguments
    let w = Int(args[1])!, h = Int(args[2])!, count = Int(args[3])!
    let feather = Double(args[4])!
    let input = FileHandle.standardInput, output = FileHandle.standardOutput
    let context = CIContext(options: [.workingColorSpace: NSNull(), .cacheIntermediates: false])
    let request = VNGeneratePersonSegmentationRequest()
    request.qualityLevel = .accurate
    request.outputPixelFormat = kCVPixelFormatType_OneComponent8
    let handler = VNSequenceRequestHandler()
    let pixels = w*h, byteCount = pixels*4
    let bounds = CGRect(x: 0, y: 0, width: w, height: h)

    func readFrame() throws -> (Data, [UInt8]) {
        var frame = Data()
        while frame.count < byteCount {
            guard let part = try input.read(upToCount: byteCount-frame.count), !part.isEmpty
                else { throw MatteError("Source ended before requested frame count") }
            frame.append(part)
        }
        var mask = [UInt8](repeating: 0, count: pixels)
        try frame.withUnsafeMutableBytes { bytes in
            var buffer: CVPixelBuffer?
            let attributes = [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary
            guard CVPixelBufferCreate(nil, w, h, kCVPixelFormatType_32BGRA, attributes, &buffer)
                    == kCVReturnSuccess, let surface = buffer
                else { throw MatteError("CVPixelBuffer allocation failed") }
            CVPixelBufferLockBaseAddress(surface, [])
            let dst = CVPixelBufferGetBaseAddress(surface)!
            let stride = CVPixelBufferGetBytesPerRow(surface)
            for y in 0..<h {
                memcpy(dst.advanced(by: y*stride), bytes.baseAddress!.advanced(by: y*w*4), w*4)
            }
            CVPixelBufferUnlockBaseAddress(surface, [])
            try handler.perform([request], on: buffer!)
            guard let result = request.results?.first else { throw MatteError("Missing Vision mask") }
            let low = CIImage(cvPixelBuffer: result.pixelBuffer)
            let full = low.transformed(by: CGAffineTransform(scaleX: CGFloat(w)/low.extent.width,
                                                              y: CGFloat(h)/low.extent.height))
            // Accurate segmentation can attach nearby props to clothing. Limit its
            // support with the independently identified people, retaining a soft margin.
            var support = full
            if #available(macOS 14.0, *) {
                let instances = VNGeneratePersonInstanceMaskRequest()
                let single = VNImageRequestHandler(cvPixelBuffer: buffer!)
                try single.perform([instances])
                if let people = instances.results?.first, !people.allInstances.isEmpty {
                    let pixels = try people.generateScaledMaskForImage(forInstances: people.allInstances,
                                                                       from: single)
                    let instanceImage = CIImage(cvPixelBuffer: pixels)
                    let margin = instanceImage.applyingFilter("CIMorphologyMaximum",
                                         parameters: [kCIInputRadiusKey: max(2, feather + 1)])
                    support = full.applyingFilter("CIMinimumCompositing",
                                             parameters: [kCIInputBackgroundImageKey: margin])
                }
            }
            let soft = support.clampedToExtent().applyingGaussianBlur(sigma: feather).cropped(to: bounds)
            mask.withUnsafeMutableBytes {
                context.render(soft, toBitmap: $0.baseAddress!, rowBytes: w, bounds: bounds,
                               format: .L8, colorSpace: nil)
            }
        }
        return (frame, mask)
    }
    var current = try autoreleasepool { try readFrame() }
    var previous = current.1
    for index in 0..<count {
        let next = try autoreleasepool { index+1 < count ? try readFrame() : current }
        let center = current.1
        current.0.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) -> Void in
            let color = raw.bindMemory(to: UInt8.self)
            for p in 0..<pixels {
                let sides: Int = Int(previous[p]) + Int(next.1[p])
                let weighted: Int = 3 * Int(center[p]) + sides + 2
                color[p*4+3] = UInt8(weighted / 5)
            }
        }
        try output.write(contentsOf: current.0)
        previous = center
        current = next
    }
}
do { try run() } catch {
    FileHandle.standardError.write(Data(("Vision: " + error.localizedDescription + "\n").utf8))
    exit(1)
}
'''

COLOR = ['-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709',
         '-color_trc', 'bt709']
FF = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n']
if __package__:
    from .visual_timeline import MID, OVERLAY
else:
    from visual_timeline import MID, OVERLAY

BG_TRACK = 'broll_bg|人物背后空镜'
FG_TRACK = 'foreground_matting|前景抠像人物'


def _binary():
    version = subprocess.check_output(['/usr/bin/swiftc', '--version'])
    key = hashlib.sha256(SWIFT.encode() + version + platform.platform().encode()).hexdigest()[:20]
    cache = Path(tempfile.gettempdir()) / f'editing-kit-person-matte-{os.getuid()}'
    cache.mkdir(mode=0o700, exist_ok=True)
    target = cache / key
    if not target.is_file():
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            src = Path(tmp) / 'main.swift'
            src.write_text(SWIFT)
            exe = src.with_suffix('')
            subprocess.run(['/usr/bin/swiftc', '-O', src, '-o', exe], check=True)
            os.replace(exe, target)
    return target


def _probe(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                                '-show_format', '-of', 'json', path]))


def verify_alpha_video(path, *, fps=None, duration_us=None):
    """Verify physical stream, presentation times and three spatially mixed masks."""
    path = Path(path)
    data = _probe(path)
    streams = data['streams']
    if len(streams) != 1 or streams[0]['codec_type'] != 'video':
        raise ValueError('透明前景仅允许一条视频流，无音轨')
    v = streams[0]
    if (path.suffix.lower() != '.mov' or 'mov' not in data['format']['format_name'].split(',')
            or v['codec_name'] != 'prores' or v['profile'] != '4444'
            or v['pix_fmt'] not in ('yuva444p10le', 'yuva444p12le', 'rgba')):
        raise ValueError('透明前景须为带真实 Alpha 的 ProRes 4444 MOV')
    if any(v.get(key) != 'bt709' for key in ('color_primaries','color_transfer','color_space')):
        raise ValueError('请在前景码流与 MOV 容器写入 BT.709 标签')
    rotations = [v.get('tags', {}).get('rotate', 0)]
    rotations.extend(side.get('rotation', 0) for side in v.get('side_data_list', []))
    if any(float(value) != 0 for value in rotations):
        raise ValueError('透明前景须无旋转')
    rate = Fraction(v['avg_frame_rate'])
    unit = Fraction(v['time_base'])
    count = int(v['nb_frames'])
    if (rate <= 0 or count < 1 or Fraction(v['r_frame_rate']) != rate
            or (fps is not None and abs(float(rate) - float(fps)) > 1e-8)):
        raise ValueError('透明前景帧率与时间线不一致')
    pts = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                                   '-show_entries', 'packet=pts', '-of', 'csv=p=0', path], text=True)
    ticks = [int(line.strip()) for line in pts.splitlines()]
    if len(ticks) != count or any(t != round(i / rate / unit) for i, t in enumerate(ticks)):
        raise ValueError('透明前景必须从零起始、恒定逐帧对齐')
    exact_duration = round(count / rate * 1_000_000)
    if (abs(int(v['duration_ts']) * unit - count / rate) > unit / 2
            or (duration_us is not None and abs(exact_duration-duration_us) > 1)):
        raise ValueError('透明前景实体时长与片段不一致')
    samples = []
    for index in sorted({0, count//2, count-1}):
        raw = subprocess.check_output(FF + ['-ss', f'{float(index/rate):.9f}', '-i', path,
            '-vf', 'alphaextract,scale=160:90:in_range=full:out_range=full,format=gray',
            '-frames:v', '1', '-f', 'rawvideo', '-'])
        if len(raw) != 160*90:
            raise ValueError('透明前景抽帧失败')
        clear = sum(v <= 16 for v in raw)
        opaque = sum(v >= 239 for v in raw)
        if min(clear, opaque) < 2:
            raise ValueError(f'第 {index} 帧缺少实测透明背景或不透明人物区域')
        samples.append(dict(frame=index, minimum=min(raw), maximum=max(raw),
                            clear_fraction=clear/len(raw), opaque_fraction=opaque/len(raw)))
    return dict(frames=count, duration_us=exact_duration, fps=str(rate), pix_fmt=v['pix_fmt'],
                width=v['width'], height=v['height'], samples=samples)


def _geometry(fps, start, duration, width, height):
    rate = Fraction(str(fps))
    count = round(Fraction(str(duration)) * rate)
    if (not 0 < rate <= 120 or not math.isfinite(start) or start < 0 or count < 1
            or min(width, height) <= 0 or width % 2 or height % 2):
        raise ValueError('视频区间、帧率或偶数画幅无效')
    return rate, count


def _scale(width, height):
    return (f'scale={width}:{height}:force_original_aspect_ratio=increase:'
            f'flags=lanczos:out_color_matrix=bt709,crop={width}:{height},setsar=1')


def render_foreground(source, output, *, start=0., duration, fps=25, width=1920,
                      height=1080, feather=1.75):
    rate, count = _geometry(fps, start, duration, width, height)
    output = Path(output)
    if output.exists() or output.suffix.lower() != '.mov' or not 0 <= feather <= 10:
        raise ValueError('请指定新的 .mov 输出与有效羽化半径')
    binary = _binary()
    decode = FF + ['-ss', str(start), '-i', source, '-map', '0:v:0', '-an', '-vf',
                   f'fps={rate},' + _scale(width, height), '-frames:v', str(count),
                   '-pix_fmt', 'bgra', '-f', 'rawvideo', '-']
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp)/output.name
        encode = FF + ['-f', 'rawvideo', '-pixel_format', 'bgra', '-video_size',
            f'{width}x{height}', '-framerate', str(rate), '-i', '-', '-an', '-vf',
            'scale=out_color_matrix=bt709:out_range=tv,format=yuva444p10le,'
            'setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709',
            '-c:v', 'prores_ks', '-profile:v',
            '4444', '-pix_fmt', 'yuva444p10le', '-alpha_bits', '16', *COLOR, '-bsf:v',
            'prores_metadata=color_primaries=bt709:color_trc=bt709:colorspace=bt709',
            '-movflags', '+write_colr', staged]
        with ExitStack() as jobs:
            decoder = jobs.enter_context(subprocess.Popen(decode, stdout=subprocess.PIPE))
            matte = jobs.enter_context(subprocess.Popen(
                [binary, str(width), str(height), str(count), str(feather)],
                stdin=decoder.stdout, stdout=subprocess.PIPE))
            decoder.stdout.close()
            try:
                encoder = subprocess.Popen(encode, stdin=matte.stdout)
            finally:
                matte.stdout.close()
            if encoder.wait() or matte.wait() or decoder.wait():
                raise ValueError('解码、Vision 抠像或 ProRes 编码失败')
        report = verify_alpha_video(staged, fps=rate, duration_us=round(count/rate*1e6))
        os.link(staged, output)
    return report


def preview_composite(source, foreground, bg_video, output, *, start=0., duration, fps=25,
                      width=1920, height=1080, alpha_start=.92, alpha_mid=.55,
                      alpha_end=0., mid_ratio=.55, title_image=None):
    """Composite main, fading B-roll, straight-alpha speaker and optional full-canvas title."""
    rate, count = _geometry(fps, start, duration, width, height)
    if not 0 <= alpha_end <= alpha_mid <= alpha_start <= 1 or not 0 < mid_ratio < 1:
        raise ValueError('请核对背景透明度端点与中点位置')
    output = Path(output)
    if output.exists() or output.suffix.lower() != '.mp4':
        raise ValueError('请指定新的 MP4 输出')
    report = verify_alpha_video(foreground, fps=rate, duration_us=round(count/rate*1e6))
    if (report['width'], report['height']) != (width, height):
        raise ValueError('前景尺寸与预览画布不符')
    # blend starts N at 1. Reach the terminal opacity on the last displayed frame.
    mid = min(count-1, max(1, math.floor(count * mid_ratio + .5)))
    t = 'max(0,N-1)'
    alpha = (f'if(lte({t},{mid}),{alpha_start}+({alpha_mid}-{alpha_start})*{t}/{max(1,mid)},'
             f'{alpha_mid}+({alpha_end}-{alpha_mid})*({t}-{mid})/{max(1,count-1-mid)})')
    prep = f'fps={rate},' + _scale(width, height) + ',format=yuv444p,setpts=PTS-STARTPTS'
    filters = (f'[0:v:0]{prep}[base];[1:v:0]{prep}[bg];'
               f"[base][bg]blend=all_expr='A*(1-({alpha}))+B*({alpha})':shortest=1[back];"
               '[2:v:0]format=yuva444p[fg];[back][fg]overlay=format=yuv444:shortest=1')
    cmd = FF + ['-ss', str(start), '-i', source, '-i', bg_video, '-i', foreground]
    if title_image:
        cmd += ['-loop', '1', '-framerate', str(rate), '-i', title_image]
        filters += ('[scene];[3:v]format=rgba,fade=t=in:st=0:d=0.32:alpha=1[title];'
                    '[scene][title]overlay=format=yuv444:shortest=1')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp)/output.name
        subprocess.run(cmd + ['-filter_complex', filters+'[out]', '-map', '[out]', '-map',
            '0:a:0?', '-t', str(float(count/rate)), '-c:v', 'libx264', '-crf', '16',
            '-g', str(round(rate)), '-pix_fmt', 'yuv420p', *COLOR, '-c:a', 'aac',
            '-b:a', '256k', '-movflags', '+faststart', staged], check=True)
        video = next(v for v in _probe(staged)['streams'] if v['codec_type'] == 'video')
        if int(video['nb_frames']) != count or Fraction(video['avg_frame_rate']) != rate:
            raise ValueError('预览区间不足或帧率与前景不一致')
        os.link(staged, output)


def verify_foreground_segment(path, segment, fps, material):
    target = segment['target_timerange']
    source = segment['source_timerange']
    if (material.get('type') != 'video' or segment.get('speed', 1) != 1 or segment.get('reverse')
            or source['start'] != 0 or source['duration'] != target['duration']
            or material['duration'] != target['duration']):
        raise ValueError('独立前景文件须从零点原速整段对齐，登记时长等于目标时长')
    for time in (target['start'], target['start'] + target['duration']):
        if abs(round(round(time*fps/1e6)*1e6/fps)-time) > 1:
            raise ValueError('透明前景切点未对齐目标帧')
    report = verify_alpha_video(path, fps=fps, duration_us=target['duration'])
    if (material.get('width'), material.get('height')) != (report['width'], report['height']):
        raise ValueError('透明前景实体尺寸与登记不符')


def _span(seg):
    r = seg["target_timerange"]
    return r["start"], r["start"] + r["duration"]


def _intersects(a, b):
    x, y = _span(a)
    u, v = _span(b)
    return x < v and u < y


def _underneath(lower, upper, *, cover=True):
    for seg in upper:
        start, end = _span(seg)
        cursor = start
        for base in sorted(lower, key=_span):
            if not _intersects(base, seg):
                continue
            a, b = _span(base)
            lo, hi = base.get("render_index"), seg.get("render_index")
            if type(lo) is not int or type(hi) is not int or lo >= hi:
                raise ValueError(f"{max(a,start)}–{min(b,end)}µs 的 render_index 须满足下层 ({lo}) < 上层 ({hi})")
            if a <= cursor:
                cursor = max(b, cursor)
        if cover and cursor < end:
            raise ValueError(f"{start}–{end}µs 的夹心层未被下层活跃片段完整覆盖")


def verify_sandwich_tracks(tracks):
    names = [t.get("name", "") for t in tracks]
    mids = [t for t in tracks if t.get("name", "").startswith(MID)]
    if FG_TRACK not in names and BG_TRACK not in names and not mids:
        return []
    if names.count(FG_TRACK) != 1:
        raise ValueError("夹心层需要独立一条透明人物轨")
    fg = names.index(FG_TRACK)
    main = next(i for i,t in enumerate(tracks) if t["type"] == "video")
    bg_name = BG_TRACK if BG_TRACK in names else OVERLAY
    if names.count(bg_name) != 1:
        raise ValueError("夹心层需要独立一条背后空镜轨或统一全屏覆盖轨")
    bg = names.index(bg_name)
    top = min((i for i,n in enumerate(names) if "古金托线" in n or n.startswith("flower|")), default=len(names))
    if not main < bg < fg < top:
        raise ValueError("夹心层从下往上应为主画面、背后空镜、透明人物、托线与花字")

    def segments(track, kind):
        segs = track.get("segments", [])
        if (track["type"] != kind or track.get("attribute", 0)&1 or not segs
                or any(not s.get("visible", True) for s in segs)):
            raise ValueError("夹心轨须启用并包含可见片段")
        return segs

    foreground = segments(tracks[fg], "video")
    backgrounds = segments(tracks[bg], "video")
    if bg_name == BG_TRACK and sorted(map(_span, backgrounds)) != sorted(map(_span, foreground)):
        raise ValueError("背后空镜与透明前景须按目标区间逐段对齐")
    backgrounds = [s for s in backgrounds if any(_intersects(s, f) for f in foreground)]
    _underneath(backgrounds, foreground)
    # Only validate the sandwich during the foreground's active intervals.
    for f in foreground:
        for b in backgrounds:
            if _intersects(b, f):
                a, z = max(_span(f)[0], _span(b)[0]), min(_span(f)[1], _span(b)[1])
                clipped = dict(b, target_timerange=dict(start=a, duration=z-a))
                _underneath([s for s in tracks[main]["segments"] if s.get("visible", True)], [clipped])
    for t in mids:
        if not bg < tracks.index(t) < fg:
            raise ValueError("中景背后主标轨须放在背后空镜与透明人物之间")
        titles = segments(t, "text")
        _underneath(backgrounds, titles)
        # Coverage by foreground and reversed z-order are independent requirements.
        for title in titles:
            start, end = _span(title)
            cursor = start
            for f in sorted(foreground, key=_span):
                if _intersects(title, f):
                    _underneath([title], [f], cover=False)
                    a, b = _span(f)
                    if a <= cursor:
                        cursor = max(cursor, b)
            if cursor < end:
                raise ValueError("中景背后主标须完全落在前景抠像人物活跃区间内")
    for seg in backgrounds:
        channels = [c for c in seg.get('common_keyframes', []) if c['property_type']=='KFTypeGlobalAlpha']
        if len(channels) != 1:
            raise ValueError('背后空镜须有一个透明度通道')
        points = channels[0]['keyframe_list']
        times = [p['time_offset'] for p in points]
        values = [p['values'][0] for p in points]
        if (len(points) not in (2, 3) or times[0] != 0 or times[-1] != seg['target_timerange']['duration']
                or not all(a < b for a,b in zip(times,times[1:]))
                or not all(1 >= a >= b >= 0 for a,b in zip(values,values[1:]))
                or values[0] <= values[-1]):
            raise ValueError('背后空镜应由实变浅，仅用首尾及可选中点')

    return backgrounds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='新建 ProRes 4444 MOV')
    parser.add_argument('--start', type=float, default=0.)
    parser.add_argument('--duration', type=float, required=True)
    parser.add_argument('--fps', default='25')
    parser.add_argument('--width', type=int, default=1920)
    parser.add_argument('--height', type=int, default=1080)
    parser.add_argument('--feather', type=float, default=1.75)
    parser.add_argument('--preview-composite', type=Path, metavar='OUTPUT.mp4')
    parser.add_argument('--bg-video', type=Path)
    parser.add_argument('--alpha-start', type=float, default=.92)
    parser.add_argument('--alpha-mid', type=float, default=.55)
    parser.add_argument('--alpha-end', type=float, default=0.)
    parser.add_argument('--title-image', type=Path, help='同画幅透明标题 PNG')
    args = parser.parse_args()
    if args.preview_composite and not args.bg_video:
        parser.error('--preview-composite 需要 --bg-video')
    geometry = {key: getattr(args,key) for key in ('start','duration','fps','width','height')}
    report = render_foreground(args.source,args.output,feather=args.feather,**geometry)
    if args.preview_composite:
        preview_composite(args.source,args.output,args.bg_video,args.preview_composite,
                          alpha_start=args.alpha_start,alpha_mid=args.alpha_mid,alpha_end=args.alpha_end,
                          title_image=args.title_image,**geometry)
    print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__':
    main()
