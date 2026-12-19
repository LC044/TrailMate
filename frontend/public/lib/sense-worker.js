// Dedicated worker. Uses the same local ONNX Runtime distribution as Silero.
importScripts('/lib/vad_v2/ort.wasm.min.js')
ort.env.wasm.numThreads = 1
ort.env.wasm.wasmPaths = location.origin + '/lib/vad_v2/'

const windowFn = Float32Array.from({ length: 400 }, (_, i) => 0.54 - 0.46 * Math.cos(2 * Math.PI * i / 399))
const cos = Float64Array.from({ length: 256 }, (_, i) => Math.cos(-2 * Math.PI * i / 512))
const sin = Float64Array.from({ length: 256 }, (_, i) => Math.sin(-2 * Math.PI * i / 512))
const mel = hz => 1127 * Math.log1p(hz / 700)
const filters = Array.from({ length: 80 }, (_, i) => {
  const weights = []
  for (let j = 1; j < 256; ++j) {
    const p = (mel(j * 16000 / 512) - mel(20)) * 81 / (mel(8000) - mel(20))
    const w = 1 - Math.abs(p - i - 1)
    if (w > 0) weights.push([j, w])
  }
  return weights
})

function spectrum(x, y) {
  for (let i = 1, j = 0; i < 512; i++) {
    let bit = 256
    while (j & bit) { j ^= bit; bit >>= 1 }
    j ^= bit
    if (i < j) [x[i], x[j]] = [x[j], x[i]]
  }
  for (let size = 2; size <= 512; size *= 2) {
    const half = size / 2
    for (let base = 0; base < 512; base += size) {
      for (let i = base, k = 0; i < base + half; ++i, k += 512 / size) {
        const j = i + half
        const a = cos[k] * x[j] - sin[k] * y[j]
        const b = sin[k] * x[j] + cos[k] * y[j]
        x[j] = x[i] - a
        y[j] = y[i] - b
        x[i] += a
        y[i] += b
      }
    }
  }
  for (let i = 0; i < 256; ++i) x[i] = x[i] ** 2 + y[i] ** 2
}

let mean, scale, session, tokens
function features(samples) {
  // 25ms Hamming, 10ms stride, 80 log-Mel bins, stack 7 frames every 6 frames.
  const rows = []
  const x = new Float64Array(512), y = new Float64Array(512)
  for (let start = 0; start + 400 <= samples.length; start += 160) {
    x.fill(0)
    y.fill(0)
    let dc = 0
    for (let i = 0; i < 400; i++) dc += samples[start+i] / 400
    let prev = samples[start] - dc
    for (let i = 0; i < 400; i++) {
      const v = samples[start+i] - dc
      x[i] = (v - 0.97 * prev) * windowFn[i] * 32768
      prev = v
    }
    spectrum(x, y)
    rows.push(filters.map(filter => Math.log(Math.max(1.192e-7, filter.reduce((v, [j,w]) => v + x[j] * w, 0)))))
  }
  const out = new Float32Array(Math.ceil(rows.length / 6) * 560)
  for (let i = 0; i < out.length; i++) {
    const index = Math.floor(i / 560) * 6 + Math.floor(i % 560 / 80) - 3
    const row = rows[Math.max(0, Math.min(rows.length - 1, index))]
    out[i] = (row[i % 80] + mean[i % 560]) * scale[i % 560]
  }
  return out
}

// Read the two packed ModelProto metadata string values from the local sherpa export.
function coefficients(bytes, key) {
  const tail = bytes.subarray(-32768)
  let i = new TextDecoder('latin1').decode(tail).lastIndexOf(key + '\x12')
  if (i < 0) throw Error('missing metadata')
  i += key.length + 1
  let length = 0
  for (let shift = 0; shift < 28; shift += 7) {
    const b = tail[i++]
    length |= (b & 127) << shift
    if (b < 128) break
  }
  const values = new TextDecoder().decode(tail.subarray(i, i + length)).split(',').map(Number)
  if (values.length !== 560 || !values.every(Number.isFinite)) throw Error('bad CMVN')
  return values
}

async function load() {
  const read = async name => {
    for (const path of ['/asr/', '/api/audio/browser-model/']) {
      const res = await fetch(path + name)
      if (res.ok && !res.headers.get('content-type')?.includes('text/html')) return res
    }
    throw Error('missing model')
  }
  tokens = (await (await read('tokens.txt')).text()).trimEnd().split(/\r?\n/).map(line => line.slice(0, line.lastIndexOf(' ')))
  const bytes = new Uint8Array(await (await read('model.int8.onnx')).arrayBuffer())
  mean = coefficients(bytes, 'neg_mean')
  scale = coefficients(bytes, 'inv_stddev')
  session = await ort.InferenceSession.create(bytes, {executionProviders:['wasm']})
}

async function recognize(samples) {
  const x = features(samples)
  const scalar = v => new ort.Tensor('int32', Int32Array.of(v), [1])
  const {logits} = await session.run({
    x: new ort.Tensor('float32', x, [1, x.length / 560, 560]),
    x_length: scalar(x.length / 560), language: scalar(0), text_norm: scalar(14)
  })
  const n = logits.dims[2], data = logits.data
  let raw = '', last = -1
  for (let i = 0; i < data.length; i += n) {
    let k = 0
    for (let j = 1; j < n; j++) if (data[i+j] > data[i+k]) k = j
    if (k !== last && k > 2) raw += tokens[k] || ''
    last = k
  }
  logits.dispose()
  const text = raw.replace(/<\|[^|>]+\|>/g, '').replaceAll('▁', ' ').trim()
  const emotion = /HAPPY|Laughter/.test(raw) ? 'happy' : /SAD|Sigh|Yawn/.test(raw) ? 'tired' : 'neutral'
  return {text, emotion}
}

self.onmessage = async ({data}) => {
  try {
    if (data.samples) self.postMessage({id:data.id, ...await recognize(data.samples)})
    else { await load(); self.postMessage({ready:true}) }
  } catch (e) { self.postMessage({error:String(e)}) }
}
