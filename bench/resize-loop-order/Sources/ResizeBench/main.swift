// Benchmark: loop order vs. arithmetic in a Pillow-exact horizontal resample pass.
//
// The Swift port of a photo organizer reimplemented Pillow's fixed-point
// BILINEAR resize so its outputs match Python byte for byte. The first version
// walked the interleaved-RGB source one output COLUMN at a time (outer loop
// over x, middle loop over y), so every step jumped a full source row. It was
// later rewritten row-first with flat Int32 coefficients. That fix changed two
// things at once; this benchmark separates them with a 2×2 design:
//
//                         Int64 [[k]] + bounds checks   Int32 flat + pointers
//   columns-first (x, y)  A  original                   B
//   rows-first    (y, x)  C                             D  shipped fix
//
// All four produce byte-identical output (checked before timing).
// Usage: swift run -c release resize-bench [--reps N] [--out path.json]

import Darwin
import Foundation

// MARK: - Coefficients (Pillow Resample.c, PRECISION_BITS = 22, bilinear)

let precisionBits = 22

struct Coeffs {          // the original array-of-arrays layout
    var xmin: Int
    var k: [Int64]
}

struct FlatCoeffs {      // the shipped structure-of-arrays layout
    var xmin: [Int32] = []
    var cnt: [Int32] = []
    var off: [Int] = []
    var k: [Int32] = []
    init(_ c: [Coeffs]) {
        for e in c {
            xmin.append(Int32(e.xmin)); cnt.append(Int32(e.k.count)); off.append(k.count)
            k.append(contentsOf: e.k.map(Int32.init))
        }
    }
}

func precomputeCoeffs(inSize: Int, outSize: Int) -> [Coeffs] {
    let scale = Double(inSize) / Double(outSize)
    let filterScale = max(scale, 1.0)
    let ss = 1.0 / filterScale
    let support = 1.0 * filterScale
    let one = Double(1 << precisionBits)
    var plan = [Coeffs]()
    for xx in 0..<outSize {
        let center = (Double(xx) + 0.5) * scale
        let xmin = max(Int(center - support + 0.5), 0)
        let xmax = min(Int(center + support + 0.5), inSize)
        let count = xmax - xmin
        var w = [Double](repeating: 0, count: count)
        var ww = 0.0
        for x in 0..<count {
            let a = abs((Double(x + xmin) - center + 0.5) * ss)
            w[x] = a < 1.0 ? 1.0 - a : 0.0
            ww += w[x]
        }
        plan.append(Coeffs(xmin: xmin, k: w.map { Int64(($0 / ww * one) + 0.5) }))
    }
    return plan
}

@inline(__always) func q64(_ a: Int64) -> UInt8 { let v = a >> Int64(precisionBits); return v <= 0 ? 0 : v >= 255 ? 255 : UInt8(v) }
@inline(__always) func q32(_ a: Int32) -> UInt8 { let v = a >> Int32(precisionBits); return v <= 0 ? 0 : v >= 255 ? 255 : UInt8(v) }

// MARK: - The four horizontal passes. Same taps, same order, same rounding.

/// A: the original. Column-outer over a row-major buffer, Int64 array-of-arrays, checked subscripts.
@inline(never)
func passA(_ src: [UInt8], _ w: Int, _ h: Int, _ ow: Int, _ plan: [Coeffs], _ tmp: inout [UInt8]) {
    let bias = Int64(1 << (precisionBits - 1))
    for x in 0..<ow {
        let c = plan[x]
        for y in 0..<h {
            let row = y * w
            var a0 = bias, a1 = bias, a2 = bias
            for i in 0..<c.k.count {
                let px = (row + c.xmin + i) * 3
                a0 &+= Int64(src[px]) &* c.k[i]
                a1 &+= Int64(src[px + 1]) &* c.k[i]
                a2 &+= Int64(src[px + 2]) &* c.k[i]
            }
            let t = (y * ow + x) * 3
            tmp[t] = q64(a0); tmp[t + 1] = q64(a1); tmp[t + 2] = q64(a2)
        }
    }
}

/// B: original loop order, shipped arithmetic.
@inline(never)
func passB(_ src: [UInt8], _ w: Int, _ h: Int, _ ow: Int, _ f: FlatCoeffs, _ tmp: inout [UInt8]) {
    let bias = Int32(1 << (precisionBits - 1))
    tmp.withUnsafeMutableBufferPointer { tp in src.withUnsafeBufferPointer { sp in f.k.withUnsafeBufferPointer { kp in
        for x in 0..<ow {
            let base = Int(f.xmin[x]), n = Int(f.cnt[x]), off = f.off[x]
            for y in 0..<h {
                let row = y * w
                var a0 = bias, a1 = bias, a2 = bias
                var i = 0
                while i < n {
                    let px = (row + base + i) * 3, k = kp[off + i]
                    a0 &+= Int32(sp[px]) &* k; a1 &+= Int32(sp[px + 1]) &* k; a2 &+= Int32(sp[px + 2]) &* k
                    i += 1
                }
                let t = (y * ow + x) * 3
                tp[t] = q32(a0); tp[t + 1] = q32(a1); tp[t + 2] = q32(a2)
            }
        }
    }}}
}

/// C: shipped loop order, original arithmetic.
@inline(never)
func passC(_ src: [UInt8], _ w: Int, _ h: Int, _ ow: Int, _ plan: [Coeffs], _ tmp: inout [UInt8]) {
    let bias = Int64(1 << (precisionBits - 1))
    for y in 0..<h {
        let row = y * w
        for x in 0..<ow {
            let c = plan[x]
            var a0 = bias, a1 = bias, a2 = bias
            for i in 0..<c.k.count {
                let px = (row + c.xmin + i) * 3
                a0 &+= Int64(src[px]) &* c.k[i]
                a1 &+= Int64(src[px + 1]) &* c.k[i]
                a2 &+= Int64(src[px + 2]) &* c.k[i]
            }
            let t = (y * ow + x) * 3
            tmp[t] = q64(a0); tmp[t + 1] = q64(a1); tmp[t + 2] = q64(a2)
        }
    }
}

/// D: the shipped fix. Row-outer, flat Int32 coefficients, unsafe pointers.
@inline(never)
func passD(_ src: [UInt8], _ w: Int, _ h: Int, _ ow: Int, _ f: FlatCoeffs, _ tmp: inout [UInt8]) {
    let bias = Int32(1 << (precisionBits - 1))
    tmp.withUnsafeMutableBufferPointer { tp in src.withUnsafeBufferPointer { sp in f.k.withUnsafeBufferPointer { kp in
        for y in 0..<h {
            let row = y * w, trow = y * ow * 3
            for x in 0..<ow {
                let base = Int(f.xmin[x]), n = Int(f.cnt[x]), off = f.off[x]
                var a0 = bias, a1 = bias, a2 = bias
                var i = 0
                while i < n {
                    let px = (row + base + i) * 3, k = kp[off + i]
                    a0 &+= Int32(sp[px]) &* k; a1 &+= Int32(sp[px + 1]) &* k; a2 &+= Int32(sp[px + 2]) &* k
                    i += 1
                }
                let t = trow + x * 3
                tp[t] = q32(a0); tp[t + 1] = q32(a1); tp[t + 2] = q32(a2)
            }
        }
    }}}
}

// MARK: - Measurement

struct Counters { var ns: UInt64; var cycles: UInt64; var instr: UInt64; var energyNJ: UInt64; var pTime: UInt64; var time: UInt64 }

var timebase = mach_timebase_info_data_t()
mach_timebase_info(&timebase)

func snapshot() -> Counters {
    var ri = rusage_info_v6()
    _ = withUnsafeMutablePointer(to: &ri) { p in
        p.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { proc_pid_rusage(getpid(), RUSAGE_INFO_V6, $0) }
    }
    let ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
    return Counters(ns: ns, cycles: ri.ri_cycles, instr: ri.ri_instructions, energyNJ: ri.ri_energy_nj,
                    pTime: ri.ri_user_ptime &+ ri.ri_system_ptime, time: ri.ri_user_time &+ ri.ri_system_time)
}

func median(_ v: [Double]) -> Double { let s = v.sorted(); return s.count % 2 == 1 ? s[s.count / 2] : (s[s.count / 2 - 1] + s[s.count / 2]) / 2 }
func mad(_ v: [Double]) -> Double { let m = median(v); return median(v.map { abs($0 - m) }) }

func makeImage(_ w: Int, _ h: Int, seed: UInt64) -> [UInt8] {
    var s = seed
    var px = [UInt8](repeating: 0, count: w * h * 3)
    for y in 0..<h {
        for x in 0..<w {
            s = s &* 6364136223846793005 &+ 1442695040888963407
            let noise = Int(s >> 59)                       // 0...31
            let i = (y * w + x) * 3
            px[i] = UInt8((x * 255 / w + noise) & 255)
            px[i + 1] = UInt8((y * 255 / h + noise) & 255)
            px[i + 2] = UInt8(((x + y) * 127 / (w + h) + noise * 2) & 255)
        }
    }
    return px
}

var reps = 15
var outPath = "results.json"
var args = CommandLine.arguments.dropFirst().makeIterator()
while let a = args.next() {
    if a == "--reps", let v = args.next(), let n = Int(v) { reps = n }
    if a == "--out", let v = args.next() { outPath = v }
}

// Short bursts separated by sleeps can be scheduled onto efficiency cores,
// which would mix a core-type change into the comparison. Ask for the
// highest QoS (inherited by the concurrent workers) and record the P-core
// share of every timed region so any E-core trial is visible in the data.
pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0)
let thermalAtStart = ProcessInfo.processInfo.thermalState.rawValue

let sizes: [(Int, Int)] = [(1008, 756), (2016, 1512), (2880, 2160), (4032, 3024), (6048, 4536)]
let outW = 224
let names = ["A", "B", "C", "D"]
var rng = SystemRandomNumberGenerator()
var report: [[String: Any]] = []

for (w, h) in sizes {
    let src = makeImage(w, h, seed: 20261130)
    let coeffs = precomputeCoeffs(inSize: w, outSize: outW)
    let flat = FlatCoeffs(coeffs)
    var outs = [[UInt8]](repeating: [UInt8](repeating: 0, count: h * outW * 3), count: 4)

    func run(_ v: Int) {
        switch v {
        case 0: passA(src, w, h, outW, coeffs, &outs[0])
        case 1: passB(src, w, h, outW, flat, &outs[1])
        case 2: passC(src, w, h, outW, coeffs, &outs[2])
        default: passD(src, w, h, outW, flat, &outs[3])
        }
    }

    // Correctness first: every variant must match D byte for byte.
    for v in 0..<4 { run(v) }
    let identical = outs.allSatisfy { $0 == outs[3] }
    precondition(identical, "variant outputs differ at \(w)x\(h)")

    var ms = [[Double]](repeating: [], count: 4)
    var cyc = [[Double]](repeating: [], count: 4)
    var ins = [[Double]](repeating: [], count: 4)
    var nj = [[Double]](repeating: [], count: 4)
    var pshare = [[Double]](repeating: [], count: 4)
    for _ in 0..<2 { for v in 0..<4 { run(v) } }             // warm-up
    let iters = max(1, (6048 * 4536) / (w * h))                // ~40+ ms per timed region
    for _ in 0..<reps {
        for v in (0..<4).shuffled(using: &rng) {              // interleaved, shuffled order per round
            // Repeat the pass so each timed region is at least ~40 ms of work;
            // short isolated bursts get scheduled onto efficiency cores.
            let a = snapshot(); for _ in 0..<iters { run(v) }; let b = snapshot()
            let n = Double(iters)
            ms[v].append(Double(b.ns - a.ns) / 1e6 / n)
            cyc[v].append(Double(b.cycles - a.cycles) / n)
            ins[v].append(Double(b.instr - a.instr) / n)
            nj[v].append(Double(b.energyNJ - a.energyNJ) / n)
            let dt = Double(b.time - a.time)
            pshare[v].append(dt > 0 ? Double(b.pTime - a.pTime) / dt : 0)
        }
    }

    let srcMB = Double(w * h * 3) / 1_048_576
    var row: [String: Any] = ["width": w, "height": h, "source_mb": (srcMB * 10).rounded() / 10,
                              "out_width": outW, "passes_per_trial": max(1, (6048 * 4536) / (w * h)), "taps": coeffs[outW / 2].k.count, "outputs_identical": identical]
    var variants: [String: Any] = [:]
    for v in 0..<4 {
        variants[names[v]] = [
            "ms_median": median(ms[v]), "ms_mad": mad(ms[v]), "ms_samples": ms[v],
            "cycles_median": median(cyc[v]), "instructions_median": median(ins[v]),
            "energy_mj_median": median(nj[v]) / 1e6, "p_time_share_median": median(pshare[v]),
            "p_time_share_min": pshare[v].min() ?? 0,
        ]
    }
    row["variants"] = variants
    report.append(row)
    let m = (0..<4).map { median(ms[$0]) }
    let minP = (0..<4).map { pshare[$0].min() ?? 0 }.min() ?? 0
    print(String(format: "%5dx%-5d %6.1f MB   A %8.2f ms   B %8.2f   C %8.2f   D %8.2f   A/D %5.1fx   min P-share %.2f",
                 w, h, srcMB, m[0], m[1], m[2], m[3], m[0] / m[3], minP))
}

// MARK: - Experiment 2: concurrent workers share L2 and memory bandwidth.
// The app ran a 4-wide pipeline, so several resizes competed for the same
// cache and DRAM. Each worker gets its own 4032x3024 image and output buffer.
// Every (worker count, variant) pair is interleaved in a fresh shuffled order
// each round, so heat building up over the run can't line up with one
// configuration. Each trial logs the thermal state, the effective clock speed
// (process cycles / process CPU time) and the P-core share of CPU time.

let (cw, ch) = (4032, 3024)
let cCoeffs = precomputeCoeffs(inSize: cw, outSize: outW)
let cFlat = FlatCoeffs(cCoeffs)
let workerCounts = [1, 4, 8]
let imgs = (0..<workerCounts.max()!).map { makeImage(cw, ch, seed: 99 &+ UInt64($0)) }
let ticksToNs = Double(timebase.numer) / Double(timebase.denom)

struct Trial { var wallMs: Double; var ghz: Double; var pShare: Double; var thermal: Int }
var trials = [String: [Trial]]()
let combos = workerCounts.flatMap { w in (0..<4).map { (w, $0) } }
for round in 0..<(reps + 1) {
    for (workers, v) in combos.shuffled(using: &rng) {
        usleep(50_000)
        let a = snapshot()
        DispatchQueue.concurrentPerform(iterations: workers) { i in
            var tmp = [UInt8](repeating: 0, count: ch * outW * 3)
            switch v {
            case 0: passA(imgs[i], cw, ch, outW, cCoeffs, &tmp)
            case 1: passB(imgs[i], cw, ch, outW, cFlat, &tmp)
            case 2: passC(imgs[i], cw, ch, outW, cCoeffs, &tmp)
            default: passD(imgs[i], cw, ch, outW, cFlat, &tmp)
            }
        }
        let b = snapshot()
        guard round > 0 else { continue }                     // round 0 is warm-up
        let cpuNs = Double(b.time - a.time) * ticksToNs
        trials["\(workers)-\(v)", default: []].append(Trial(
            wallMs: Double(b.ns - a.ns) / 1e6,
            ghz: cpuNs > 0 ? Double(b.cycles - a.cycles) / cpuNs : 0,
            pShare: b.time > a.time ? Double(b.pTime - a.pTime) / Double(b.time - a.time) : 0,
            thermal: ProcessInfo.processInfo.thermalState.rawValue))
    }
}

var concurrency: [[String: Any]] = []
for workers in workerCounts {
    var vs: [String: Any] = [:]
    var m = [Double]()
    for v in 0..<4 {
        let t = trials["\(workers)-\(v)"]!
        let walls = t.map(\.wallMs)
        m.append(median(walls) / Double(workers))
        vs[names[v]] = ["wall_ms_median": median(walls), "wall_ms_mad": mad(walls),
                        "ms_per_image_median": median(walls) / Double(workers), "wall_ms_samples": walls,
                        "effective_ghz_median": median(t.map(\.ghz)), "p_time_share_median": median(t.map(\.pShare)),
                        "thermal_states": t.map(\.thermal)]
    }
    concurrency.append(["workers": workers, "width": cw, "height": ch, "variants": vs])
    let g = (0..<4).map { median(trials["\(workers)-\($0)"]!.map(\.ghz)) }
    let ps = median(trials["\(workers)-3"]!.map(\.pShare))
    let worst = trials.filter { $0.key.hasPrefix("\(workers)-") }.flatMap { $0.value.map(\.thermal) }.max() ?? 0
    print(String(format: "%d workers  ms/image   A %7.2f   B %7.2f   C %7.2f   D %7.2f   A/D %4.2fx  B/D %4.2fx   GHz A %.2f D %.2f   D P-share %.2f   max thermal %d",
                 workers, m[0], m[1], m[2], m[3], m[0] / m[3], m[1] / m[3], g[0], g[3], ps, worst))
}

var host = utsname(); uname(&host)
var brand = [CChar](repeating: 0, count: 128); var len = 128
sysctlbyname("machdep.cpu.brand_string", &brand, &len, nil, 0)
let meta: [String: Any] = [
    "run_at": ISO8601DateFormatter().string(from: Date()),
    "cpu": String(cString: brand),
    "os": ProcessInfo.processInfo.operatingSystemVersionString,
    "thermal_state_at_start": thermalAtStart,
    "thermal_state_at_end": ProcessInfo.processInfo.thermalState.rawValue,
    "low_power_mode": ProcessInfo.processInfo.isLowPowerModeEnabled,
    "reps": reps, "filter": "bilinear (Pillow fixed point, 22-bit)", "pass": "horizontal",
    "variants": ["A": "columns-first, Int64 array-of-arrays, checked", "B": "columns-first, Int32 flat, pointers",
                 "C": "rows-first, Int64 array-of-arrays, checked", "D": "rows-first, Int32 flat, pointers (shipped)"],
    "sizes": report,
    "concurrency": concurrency,
]
let data = try JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys])
try data.write(to: URL(fileURLWithPath: outPath))
print("wrote \(outPath)")
