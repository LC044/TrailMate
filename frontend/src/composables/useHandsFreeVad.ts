import { useBrowserAsr } from './useBrowserAsr'
import type { MicVAD as MicVADType } from '@ricky0123/vad-web'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { learnRhythm, needsMoreSpeech, silenceWindow, voiceTiming, type ConversationMode } from './voiceTiming'

function getGlobalVad(): { MicVAD: typeof MicVADType; utils: any } {
  const g = (window as any).vad
  if (!g || !g.MicVAD) {
    throw new Error('本地 /lib/vad_v2/bundle.min.js 未加载')
  }
  return g
}

export interface AudioInputItem {
  deviceId: string
  label: string
  isWirelessOrExternal: boolean
}

export interface VoiceprintSpeakerItem {
  role: string
  label: string
  sample_count: number
}

export interface VoiceprintInfo {
  enrolled: boolean
  enabled: boolean
  sample_count: number
  speaker_count?: number
  speakers?: VoiceprintSpeakerItem[]
  threshold: number
}

export interface WakewordInfo {
  enabled: boolean
  engine: string
  kws_ready: boolean
  state: 'always_listen' | 'standby' | 'awake'
  is_awake: boolean
  awake_remaining_sec: number
  awake_window_sec: number
  follow_avatar: boolean
  sensitivity: 'high' | 'standard' | 'strict'
  custom_keywords: string[]
  active_keywords: string[]
  primary_keyword: string
  invalid_keywords: string[]
  last_woken_keyword: string
}

export interface HandsFreeVadOptions {
  onSpeechOnset: () => void
  onBargeIn: () => void
  onHold: (held: boolean) => void
  onSoftDuck?: (ducked: boolean) => void
  isAiSpeaking?: () => boolean
  isAiThinking?: () => boolean
  isVoiceprintLockActive?: () => boolean
  isWakewordEnabled?: () => boolean
  isWakewordStandby?: () => boolean
  getAssistantName?: () => string
  onVoiceprintUpdated?: (vp: VoiceprintInfo) => void
  onWakewordUpdated?: (ww: WakewordInfo) => void
}

const EXTERNAL_MIC_RE = /(wireless|saramonic|枫笛|dji|rode|boya|hollyland|猛玛|lavalier|usb|headset|bluetooth|蓝牙|无线|领夹|外接)/i

function normalizeFarFieldFloat32(samples: Float32Array): Float32Array {
  let maxPeak = 0
  for (let i = 0; i < samples.length; i++) {
    const a = Math.abs(samples[i])
    if (a > maxPeak) maxPeak = a
  }
  // 极微弱底噪 (<= 0.01) 或正常响度 (>= 0.36) 保持原波形不拉升，避免放大头尾底噪干扰声母识别
  if (maxPeak <= 0.01 || maxPeak >= 0.36) return samples
  const gain = Math.min(2.4, 0.46 / maxPeak)
  const out = new Float32Array(samples.length)
  for (let i = 0; i < samples.length; i++) {
    out[i] = Math.max(-0.96, Math.min(0.96, samples[i] * gain))
  }
  return out
}

export function useHandsFreeVad(opts: HandsFreeVadOptions) {
  const handsFreeActive = ref(false)
  const manualRecording = ref(false)
  const isUserSpeaking = ref(false)
  const isTranscribing = ref(false)
  const isEnrollingVoiceprint = ref(false)
  const micVolume = ref(0)
  const speechProbability = ref(0)
  const micStatusNote = ref('')

  const audioInputs = ref<AudioInputItem[]>([])
  const selectedMicDeviceId = ref<string>(
    (typeof localStorage !== 'undefined' && (localStorage.getItem('trailmate_mic_id') ?? localStorage.getItem('tibet_copilot_mic_id'))) || '',
  )

  let micVad: MicVADType | null = null
  let activeStream: MediaStream | null = null
  const micState = ref<'off' | 'live' | 'muted' | 'lost' | 'error'>('off')

  function monitorMic(stream: MediaStream) {
    activeStream = stream
    const track = stream.getAudioTracks()[0]
    const update = () => {
      if (stream !== activeStream) return
      micState.value = !track || track.readyState === 'ended' ? 'lost' : track.muted ? 'muted' : 'live'
    }
    track?.addEventListener('mute', update)
    track?.addEventListener('unmute', update)
    track?.addEventListener('ended', update)
    update()
    void refreshAudioDevices()
    return stream
  }

  function stopMicStream(stream: MediaStream) {
    if (stream === activeStream) {
      activeStream = null
      micState.value = 'off'
    }
    stream.getTracks().forEach(track => track.stop())
  }
  let manualRecorderCtx: AudioContext | null = null
  let manualSource: MediaStreamAudioSourceNode | null = null
  let manualProc: ScriptProcessorNode | null = null
  let manualSink: GainNode | null = null
  let manualChunks: Float32Array[] = []
  let noteTimer = 0
  let enrollTimer = 0

  // 声学增益调制回声判别器状态 (Acoustic Gain-Modulation Echo Discriminator)：
  // 当平板最大音量外放有非线性残响漏过浏览器 WebRTC AEC3 时，通过 -26dB 瞬态扬声器压音探测麦克风能量是否随扬声器同步坍缩：
  // - 纯扬声器自回声：随扬声器 -26dB 同步衰减 >62%，判定为自回声并自适应记忆回声包络上限，零误打断、零循环泵音、零错误上传；
  // - 真实外部人声：独立于扬声器增益，压音期间能量与声带概率依然稳定保持 -> 约 256ms 立即确认真人打断！
  const recentFrameRms: number[] = []
  let probeState: 'idle' | 'settling' | 'measuring' = 'idle'
  let probeFrameCount = 0
  let probePreDuckRms = 0
  let probeMeasureRmsSum = 0
  let probeMeasureProbSum = 0
  let probeConsecTriggerFrames = 0
  let learnedEchoCeilingRms = 0
  let echoProbeCooldownUntilMs = 0
  let segmentStartedDuringAi = false
  let segmentConfirmedHuman = false
  let humanConfirmedAtMs = 0
  let vadSegmentStartMs = 0
  let voicedMs = 0
  let endSilenceMs = 480
  let postAiContinuedVoicedFrames = 0

  function resetEchoProbeState(clearLearnedCeiling = false) {
    recentFrameRms.length = 0
    probeState = 'idle'
    probeFrameCount = 0
    probePreDuckRms = 0
    probeMeasureRmsSum = 0
    probeMeasureProbSum = 0
    probeConsecTriggerFrames = 0
    segmentStartedDuringAi = false
    segmentConfirmedHuman = false
    humanConfirmedAtMs = 0
    vadSegmentStartMs = 0
    postAiContinuedVoicedFrames = 0
    if (clearLearnedCeiling) {
      learnedEchoCeilingRms = 0
      echoProbeCooldownUntilMs = 0
    }
  }

  function showGentleNote(msg: string, durationMs = 2800) {
    micStatusNote.value = msg
    if (noteTimer) clearTimeout(noteTimer)
    if (durationMs > 0) {
      noteTimer = window.setTimeout(() => {
        if (micStatusNote.value === msg) micStatusNote.value = ''
      }, durationMs)
    }
  }

  async function refreshAudioDevices() {
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.enumerateDevices) return
    try {
      const devs = await navigator.mediaDevices.enumerateDevices()
      const inputs = devs
        .filter((d) => d.kind === 'audioinput')
        .map((d, idx) => {
          const lbl = d.label || `麦克风设备 ${idx + 1}`
          return {
            deviceId: d.deviceId,
            label: lbl,
            isWirelessOrExternal: EXTERNAL_MIC_RE.test(lbl),
          }
        })
      audioInputs.value = inputs

      // 若之前保存的设备已拔出，自动回退默认麦克风（平板自带麦 / 系统默认无线麦）
      if (
        selectedMicDeviceId.value &&
        inputs.length > 0 &&
        !inputs.some((x) => x.deviceId === selectedMicDeviceId.value)
      ) {
        selectedMicDeviceId.value = ''
        if (handsFreeActive.value) {
          showGentleNote('外接麦已断开，已自动切回本机麦克风', 2800)
          await restartHandsFreeIfActive()
        }
      }
    } catch {}
  }

  async function openConfiguredMicStream(): Promise<MediaStream> {
    const chosen = audioInputs.value.find((d) => d.deviceId === selectedMicDeviceId.value)
    const isNearFieldExternal = Boolean(chosen?.isWirelessOrExternal)

    const audioConstraints: MediaTrackConstraints = {
      channelCount: 1,
      // 平板/电脑自带远场麦保留单层硬件 AEC+NS（后端不再二次叠 GTCRN）；近讲领夹麦/耳机麦关闭有损频谱降噪与 AGC 保留完整清辅音细节
      echoCancellation: true,
      noiseSuppression: !isNearFieldExternal,
      autoGainControl: !isNearFieldExternal,
    }
    if (selectedMicDeviceId.value) {
      audioConstraints.deviceId = { exact: selectedMicDeviceId.value }
    }

    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints })
      return monitorMic(s)
    } catch {
      // 若指定 deviceId 失效，静默降级为系统默认麦克风（严守零弹窗红线）
      selectedMicDeviceId.value = ''
      const s = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      })
      return monitorMic(s)
    }
  }

  const browserAsr = useBrowserAsr()
  const conversationMode = ref<ConversationMode>('solo')
  try {
    const mode = localStorage.getItem('conversation-mode')
    if (mode === 'group' || mode === 'quiet') conversationMode.value = mode
  } catch {}
  watch(conversationMode, mode => {
    cancelDraft()
    try { localStorage.setItem('conversation-mode', mode) } catch {}
  })
  const partial = ref('')
  const nod = ref(false)
  const client = Date.now().toString(36) + Math.random().toString(36).slice(2)
  let seq = 0
  let finalRequest: AbortController | undefined
  let previewRequest: AbortController | undefined
  let speaking = false
  let waitingForIdentity = false
  let resumeHandsFree = false
  let disposed = false
  let silentMs = 0
  let longestPause = 0
  let nextPreview = 0
  let previewVoicedMs = -1
  let firstCandidate = 0
  let lastSpeech = 0
  let nextNod = 0
  const frames: Float32Array[] = []

  let pendingDraft = 0
  function cancelDraft() {
    if (!pendingDraft) return
    seq = pendingDraft
    pendingDraft = 0
    const body = new URLSearchParams({ client, seq: String(seq), cancel: 'true' })
    void fetch('/api/audio/prepare', { method: 'POST', body }).catch(() => {})
  }

  function maybePrepare() {
    if (!speaking || !segmentConfirmedHuman || pendingDraft || silentMs < 96 || voicedMs < 640 ||
      longestPause >= 256 || frames.length >= 187 || previewVoicedMs !== voicedMs ||
      !partial.value || partial.value.length > 80 || needsMoreSpeech(partial.value) ||
      conversationMode.value !== 'solo' || segmentStartedDuringAi || waitingForIdentity ||
      opts.isVoiceprintLockActive?.() || opts.isWakewordEnabled?.() || opts.isWakewordStandby?.() ||
      opts.isAiSpeaking?.() || opts.isAiThinking?.()) return
    pendingDraft = seq + 1
    const body = new URLSearchParams({ client, seq: String(pendingDraft), text: partial.value })
    void fetch('/api/audio/prepare', { method: 'POST', body }).catch(() => {})
  }

  function resetPreview(keepDraft = false) {
    if (!keepDraft) cancelDraft()
    previewRequest?.abort()
    previewRequest = undefined
    partial.value = ''
    previewVoicedMs = -1
    speaking = false
    frames.length = 0
    nod.value = false
  }

  function release() {
    waitingForIdentity = false
    opts.onHold(false)
    opts.onSoftDuck?.(false)
  }

  function barge() {
    if (opts.isWakewordStandby?.()) return
    const start = firstCandidate || vadSegmentStartMs
    if (opts.isVoiceprintLockActive?.() || conversationMode.value !== 'solo') {
      waitingForIdentity = true
      opts.onHold(true)
    } else {
      opts.onBargeIn()
    }
    voiceTiming.bargeMs = Math.max(0, performance.now() - start + 32 - 250)
  }

  async function preview() {
    if (previewRequest || !speaking || opts.isWakewordStandby?.()) return
    const ctrl = previewRequest = new AbortController()
    const capturedVoicedMs = voicedMs
    const timer = window.setTimeout(() => ctrl.abort(), 1400)
    try {
      const samples = normalizeFarFieldFloat32(mergeChunks(frames))
      let data
      if (browserAsr.state.value === 'ready') {
        data = await browserAsr.infer(samples, ctrl.signal, true)
        if (!data?.text || ctrl.signal.aborted) return
      }
      // With a voice lock only send a short verification sample when interrupting.
      if (!data || (waitingForIdentity && opts.isVoiceprintLockActive?.())) {
        const pcm = Int16Array.from(samples, n => Math.round(Math.max(-1, Math.min(1, n)) * 32767))
        const fd = new FormData()
        fd.append('file', new Blob([pcm]), 'preview.pcm')
        if (data) fd.append('browser_text', data.text)
        const res = await fetch('/api/audio/preview', { method: 'POST', body: fd, signal: ctrl.signal })
        data = await res.json()
      }
      if (ctrl.signal.aborted || ctrl !== previewRequest || !speaking) return
      if (data.rejected && waitingForIdentity && voicedMs > 1050) release()
      if (!data.text) return
      if (conversationMode.value !== 'solo') {
        if (waitingForIdentity && voicedMs >= 1000 && !data.text.includes(opts.getAssistantName?.())) release()
        return
      }
      partial.value = data.text
      previewVoicedMs = capturedVoicedMs
      maybePrepare()
      if (waitingForIdentity && !opts.isWakewordStandby?.()) {
        // Only the local verified preview can convert a reversible hold into a hard stop.
        opts.onBargeIn()
        waitingForIdentity = false
      }
    } catch {
      // The complete utterance still goes through normal ASR.
    } finally {
      clearTimeout(timer)
      if (previewRequest === ctrl) {
        previewRequest = undefined
        // A periodic decode may still have been busy at the start of the pause.
        if (speaking && capturedVoicedMs !== voicedMs && silentMs >= 96 && silentMs < 224 &&
          conversationMode.value === 'solo' && !segmentStartedDuringAi && frames.length < 187 &&
          voicedMs >= 640 && !ctrl.signal.aborted) void preview()
      }
    }
  }

  function observeFrame(frame: Float32Array, prob: number) {
    frames.push(frame.slice())
    if (frames.length > (speaking ? 187 : 6)) frames.shift()
    if (!speaking) return
    if (prob >= 0.50) {
      cancelDraft()
      voicedMs += 32
      longestPause = Math.max(longestPause, silentMs)
      silentMs = 0
      lastSpeech = performance.now()
    } else if (prob < 0.34) silentMs += 32
    if (!segmentConfirmedHuman || opts.isWakewordStandby?.()) return
    const soloTurn = conversationMode.value === 'solo' && !segmentStartedDuringAi &&
      !waitingForIdentity && longestPause < 256 && frames.length < 187
    const target = silenceWindow(partial.value, voicedMs, voiceTiming.pause,
      soloTurn && silentMs > 0 && previewVoicedMs === voicedMs)
    if (target !== endSilenceMs) {
      micVad?.setOptions({ redemptionMs: target })
      endSilenceMs = target
    }
    if (silentMs === 96) maybePrepare()
    const checkPause = silentMs === (soloTurn ? 96 : 128) && voicedMs >= 416 &&
      (nextPreview - voicedMs < 480 || (soloTurn && voicedMs >= 640 && voicedMs < 4000 && previewVoicedMs !== voicedMs))
    if ((conversationMode.value === 'solo' || waitingForIdentity) && (voicedMs >= nextPreview || checkPause)) {
      nextPreview = voicedMs + 800
      void preview()
    }
    if (voicedMs >= nextNod && partial.value && conversationMode.value === 'solo') {
      nextNod = voicedMs + 3840
      nod.value = true
    } else if (voicedMs > nextNod - 3328 || silentMs >= 128) nod.value = false
  }

  async function uploadFloat32Utterance(samples16k: Float32Array, source: 'handsfree' | 'manual' = 'handsfree') {
    if (source === 'manual' || samples16k.length < 3600) cancelDraft()
    if (samples16k.length < 3600) {
      release()
      return
    }
    finalRequest?.abort()
    const ctrl = finalRequest = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), 10000)
    const id = ++seq
    const prepared = pendingDraft === id
    pendingDraft = 0
    const manual = source === 'manual'
    const standby = !manual && Boolean(opts.isWakewordStandby?.())
    const duration = voicedMs
    const pause = longestPause
    const sent = performance.now()
    Object.assign(voiceTiming, { id: client + ':' + id, sent, end: manual ? sent : lastSpeech, accepted: 0, played: 0 })
    isTranscribing.value = !standby
    if (!standby) micStatusNote.value = '识别语音中…'
    try {
      const normalized = normalizeFarFieldFloat32(samples16k)
      const local = await browserAsr.infer(normalized, ctrl.signal)
      if (ctrl.signal.aborted || finalRequest !== ctrl) return
      const fd = new FormData()
      if (local?.text) {
        fd.append('browser_text', local.text)
        fd.append('browser_emotion', local.emotion)
      } else if (browserAsr.mode.value === 'browser' && !standby) {
        showGentleNote('本次使用主机识别')
      }
      if (!local?.text || opts.isVoiceprintLockActive?.() || opts.isWakewordEnabled?.()) {
        const wav = getGlobalVad().utils.encodeWAV(normalized, 1, 16000, 1, 16)
        fd.append('file', new Blob([wav], { type: 'audio/wav' }), 'utterance.wav')
      }
      fd.append('source', source)
      fd.append('client', client)
      fd.append('seq', String(id))
      if (prepared) fd.append('prepared', 'true')
      fd.append('mode', conversationMode.value)
      const res = await fetch('/api/audio/transcribe', { method: 'POST', body: fd, signal: ctrl.signal })
      if (!res.ok) throw new Error()
      const data = await res.json()
      if (finalRequest !== ctrl || ctrl.signal.aborted) return
      if (data.wakeword) opts.onWakewordUpdated?.(data.wakeword)
      if (data.ok) {
        if (data.text && !manual) learnRhythm(data.text, duration, pause)
      } else if (data.rejected_reason === 'audio_required') {
        showGentleNote('声纹或唤醒设置已变更，请重说')
      } else if (data.rejected_reason === 'voiceprint_unavailable') {
        showGentleNote('声纹暂不可用，可使用文字输入')
      } else if (data.rejected_reason === 'asr_not_ready') {
        showGentleNote('本地语音模型暂不可用')
      } else if (manual) {
        showGentleNote(data.rejected_reason === 'voiceprint_mismatch' ? '声纹未匹配' : '没听清，请再说一次')
      }
    } catch {
      if (finalRequest === ctrl) showGentleNote(ctrl.signal.aborted ? '语音识别超时，请重说' : '语音连接中断，可重试')
    } finally {
      clearTimeout(timer)
      if (finalRequest === ctrl) {
        finalRequest = undefined
        isTranscribing.value = false
        if (micStatusNote.value === '识别语音中…') micStatusNote.value = ''
        if (!speaking) release()
      }
    }
  }

  async function startSileroMicVad(): Promise<boolean> {
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      micState.value = 'error'
      showGentleNote('当前浏览器无法使用麦克风，可改用文字输入')
      return false
    }

    try {
      await destroySileroMicVad()
      const { MicVAD } = getGlobalVad()
      const globalOrt = (window as any).ort
      if (globalOrt?.env?.wasm) {
        globalOrt.env.wasm.numThreads = 1
        globalOrt.env.wasm.wasmPaths = '/lib/vad_v2/'
      }
      micVad = await MicVAD.new({
        model: 'v5',
        baseAssetPath: '/lib/vad_v2/',
        onnxWASMBasePath: '/lib/vad_v2/',
        processorType: 'auto',
        startOnLoad: true,
        // Silero-VAD v5 神经网络声带概率参数 (防吞首字清辅音 + 防句中换气被截断为半句话)
        positiveSpeechThreshold: 0.50,
        negativeSpeechThreshold: 0.34,
        minSpeechMs: 256, // AGENTS.md 红线：持续人声 >250ms 确认有效语音
        preSpeechPadMs: 480, // 预留 480ms 充足首字前导缓冲，彻底杜绝吞起音辅音
        redemptionMs: 480,
        submitUserSpeechOnPause: false,
        ortConfig: (ort) => {
          ort.env.wasm.numThreads = 1
          ort.env.wasm.wasmPaths = '/lib/vad_v2/'
        },
        getStream: () => openConfiguredMicStream(),
        pauseStream: async (s) => {
          stopMicStream(s)
        },
        resumeStream: () => openConfiguredMicStream(),
        onFrameProcessed: (probs, frame) => {
          speechProbability.value = probs.isSpeech
          observeFrame(frame, probs.isSpeech)
          let sumSq = 0
          for (let i = 0; i < frame.length; i += 2) {
            sumSq += frame[i] * frame[i]
          }
          const rms = Math.sqrt(sumSq / Math.max(1, Math.ceil(frame.length / 2)))
          const aiSpeaking = Boolean(opts.isAiSpeaking?.())

          // AI 正在外放且尚未确认真人开口时，不让扬声器残响驱动麦克风绿圈闪烁
          if (aiSpeaking && !segmentConfirmedHuman) {
            micVolume.value *= 0.65
          } else {
            const visual = Math.min(1, probs.isSpeech * 0.65 + Math.min(1, rms * 10) * 0.35)
            micVolume.value = micVolume.value * 0.45 + visual * 0.55
          }

          if (aiSpeaking) {
            postAiContinuedVoicedFrames = 0
            // 待唤醒守候态下无需在 AI 播报时做 -26dB 扬声器压音试探，彻底杜绝回声导致的音量忽大忽小抽吸卡顿
            if (opts.isWakewordStandby?.()) {
              if (probeState !== 'idle') {
                probeState = 'idle'
                opts.onSoftDuck?.(false)
              }
              return
            }
            if (probeState === 'idle') {
              recentFrameRms.push(rms)
              if (recentFrameRms.length > 3) recentFrameRms.shift()

              if (!segmentConfirmedHuman && performance.now() >= echoProbeCooldownUntilMs) {
                const echoFloor = Math.max(0.012, learnedEchoCeilingRms)
                if (probs.isSpeech >= 0.72 && rms > echoFloor) {
                  if (!probeConsecTriggerFrames) firstCandidate = performance.now()
                  probeConsecTriggerFrames += 1
                  if (probeConsecTriggerFrames >= 2) {
                    probePreDuckRms =
                      recentFrameRms.reduce((acc, v) => acc + v, 0) / Math.max(1, recentFrameRms.length)
                    probeState = 'settling'
                    probeFrameCount = 0
                    probeMeasureRmsSum = 0
                    probeMeasureProbSum = 0
                    probeConsecTriggerFrames = 0
                    opts.onSoftDuck?.(true)
                  }
                } else {
                  probeConsecTriggerFrames = 0
                }
              }
            } else if (probeState === 'settling') {
              // 等待 3 帧 (~96ms) 让 -26dB 扬声器衰减穿过音频缓冲与空气到达麦克风
              probeFrameCount += 1
              if (probeFrameCount >= 3) {
                probeState = 'measuring'
                probeFrameCount = 0
              }
            } else if (probeState === 'measuring') {
              probeMeasureRmsSum += rms
              probeMeasureProbSum += probs.isSpeech
              probeFrameCount += 1
              if (probeFrameCount >= 3) {
                const postRms = probeMeasureRmsSum / 3
                const postProb = probeMeasureProbSum / 3
                probeState = 'idle'
                opts.onSoftDuck?.(false)

                const persistedEnergy = postRms >= Math.max(0.0042, probePreDuckRms * 0.38)
                const persistedVoice = postProb >= 0.52
                if (persistedEnergy && persistedVoice && voicedMs >= 256) {
                  // 真人声源在扬声器压低 -26dB 后依然保持稳定能量与声带概率 -> 立即确认真人打断！
                  segmentConfirmedHuman = true
                  humanConfirmedAtMs = performance.now() - 260
                  isUserSpeaking.value = true
                  opts.onSpeechOnset()
                  barge()
                } else {
                  // 能量随扬声器压音同步坍缩 -> 确认为自身扬声器外放回声！大幅放宽上限(0.35)并加 2.6s 冷却窗，杜绝高动态 CosyVoice2 人声反复压音卡顿
                  learnedEchoCeilingRms = Math.min(
                    0.35,
                    Math.max(learnedEchoCeilingRms, probePreDuckRms * 1.75),
                  )
                  echoProbeCooldownUntilMs = performance.now() + 2600
                  isUserSpeaking.value = false
                }
              }
            }
          } else {
            if (probeState !== 'idle') {
              probeState = 'idle'
              opts.onSoftDuck?.(false)
            }
            probeConsecTriggerFrames = 0
            recentFrameRms.push(rms)
            if (recentFrameRms.length > 3) recentFrameRms.shift()

            // 若语音段起于 AI 尾音窗末尾，但 AI 彻底播完后用户仍在连续说话 (>=192ms)，自动追认为真实用户接话
            if (segmentStartedDuringAi && !segmentConfirmedHuman) {
              if (probs.isSpeech >= 0.62 && rms >= 0.005) {
                postAiContinuedVoicedFrames += 1
                if (postAiContinuedVoicedFrames >= 6) {
                  segmentConfirmedHuman = true
                  humanConfirmedAtMs = performance.now() - 220
                  isUserSpeaking.value = true
                  opts.onSpeechOnset()
                }
              } else {
                postAiContinuedVoicedFrames = 0
              }
            }
          }
        },
        onSpeechStart: () => {
          speaking = true
          if (!opts.isAiSpeaking?.()) firstCandidate = 0
          nextPreview = 640
          nextNod = 2400
          silentMs = longestPause = 0
          lastSpeech = performance.now()
          voicedMs = 32
          endSilenceMs = 480
          micVad?.setOptions({ redemptionMs: endSilenceMs })
          vadSegmentStartMs = performance.now()
          if (opts.isAiSpeaking?.()) {
            // 外放时先用压音探针核验声源。
            segmentStartedDuringAi = true
            segmentConfirmedHuman = false
            postAiContinuedVoicedFrames = 0
          } else {
            segmentStartedDuringAi = false
            segmentConfirmedHuman = true
            humanConfirmedAtMs = vadSegmentStartMs
            isUserSpeaking.value = true
            opts.onSpeechOnset()
          }
        },
        onSpeechRealStart: () => {
          // 若 AI 尚在思考生成阶段（尚未外放发声）且用户持续说话 >=250ms，无回声风险，已唤醒或免唤醒态直接取消旧生成
          if (!segmentStartedDuringAi && !opts.isAiSpeaking?.() && opts.isAiThinking?.()) barge()
        },
        onVADMisfire: () => {
          resetPreview()
          resetEchoProbeState()
          if (!finalRequest) release()
          // 短于 250ms 的喇叭/颠簸/轻咳：自动恢复 AI 100% 播放音量，零打断零丢字！
          isUserSpeaking.value = false
        },
        onSpeechEnd: (audio16k) => {
          resetPreview(true)
          isUserSpeaking.value = false
          if (probeState !== 'idle') {
            probeState = 'idle'
            opts.onSoftDuck?.(false)
          }

          // 若该语音段发生在 AI 外放期间（或 680ms 尾音保护窗内）且从未通过真人判别，100% 为扬声器残响，直接本地丢弃绝不上传 ASR！
          if ((segmentStartedDuringAi || opts.isAiSpeaking?.()) && !segmentConfirmedHuman) {
            segmentStartedDuringAi = false
            cancelDraft()
            if (!finalRequest) release()
            return
          }

          let cleanClip = audio16k
          if (segmentStartedDuringAi && segmentConfirmedHuman && humanConfirmedAtMs > vadSegmentStartMs + 350) {
            // 剥离真人开口打断前可能混入 VAD 缓冲区的 AI 旧播报残响，仅截取真人开口前 350ms 至句尾纯净片段
            const keepMs = Math.max(600, performance.now() - humanConfirmedAtMs + 350)
            const keepSamples = Math.min(audio16k.length, Math.round((keepMs / 1000) * 16000))
            cleanClip = audio16k.subarray(audio16k.length - keepSamples)
          }

          segmentStartedDuringAi = false
          segmentConfirmedHuman = false
          learnedEchoCeilingRms *= 0.92
          void uploadFloat32Utterance(cleanClip)
        },
      })
      if (disposed) {
        await destroySileroMicVad()
        return false
      }
      return true
    } catch (err: any) {
      await destroySileroMicVad()
      micState.value = 'error'
      const errName = String(err?.name || '')
      const errMsg = String(err?.message || err || '')
      if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError' || /permission|denied/i.test(errMsg)) {
        showGentleNote('请在浏览器弹窗点“允许”使用麦克风', 3600)
      } else if (errName === 'NotFoundError' || /device/i.test(errMsg)) {
        showGentleNote('未检测到可用麦克风设备', 3400)
      } else {
        showGentleNote(`语音引擎初始化异常: ${errMsg.slice(0, 36)}`, 4200)
      }
      return false
    }
  }

  async function destroySileroMicVad() {
    resetPreview()
    release()
    isUserSpeaking.value = false
    micVolume.value = 0
    speechProbability.value = 0
    resetEchoProbeState(false)
    if (micVad) {
      try {
        await micVad.destroy()
      } catch {}
      micVad = null
    }
    if (activeStream) {
      stopMicStream(activeStream)
    }
  }

  async function toggleHandsFree() {
    if (handsFreeActive.value) {
      handsFreeActive.value = false
      opts.onSoftDuck?.(false)
      await destroySileroMicVad()
      showGentleNote('已关闭免提通话', 1800)
      return
    }
    if (manualRecording.value) {
      await stopManualRecording(false)
    }
    showGentleNote('正在加载离线 Silero-VAD v5 神经引擎...', 2000)
    const ok = await startSileroMicVad()
    if (!ok) return
    handsFreeActive.value = true
    if (opts.isWakewordStandby?.()) {
      showGentleNote('🔔 离线语音唤醒守候中 · 喊唤醒词应答', 2400)
    } else {
      showGentleNote('Silero-VAD v5 免提在线 · 开口即聊', 2400)
    }
  }

  async function restartHandsFreeIfActive() {
    if (!handsFreeActive.value) return
    await startSileroMicVad()
  }

  async function selectMicDevice(deviceId: string) {
    selectedMicDeviceId.value = deviceId
    resetEchoProbeState(true)
    try {
      localStorage.setItem('trailmate_mic_id', deviceId)
    } catch {}
    const label = audioInputs.value.find((x) => x.deviceId === deviceId)?.label || '系统默认麦克风'
    showGentleNote(`已切换收音设备: ${label}`, 2400)
    if (handsFreeActive.value) {
      await restartHandsFreeIfActive()
    }
  }

  async function teardownManualRecorder() {
    if (manualProc) {
      try {
        manualProc.onaudioprocess = null
        manualProc.disconnect()
      } catch {}
      manualProc = null
    }
    if (manualSource) {
      try {
        manualSource.disconnect()
      } catch {}
      manualSource = null
    }
    if (manualSink) {
      try {
        manualSink.disconnect()
      } catch {}
      manualSink = null
    }
    if (!handsFreeActive.value && activeStream) {
      stopMicStream(activeStream)
    }
    if (manualRecorderCtx) {
      try {
        await manualRecorderCtx.close()
      } catch {}
      manualRecorderCtx = null
    }
  }

  async function captureFixedOrManual16k(
    onComplete: (samples16k: Float32Array) => Promise<void>,
    autoStopMs = 0,
  ): Promise<boolean> {
    try {
      const s = await openConfiguredMicStream()
      const Ctx = window.AudioContext || (window as any).webkitAudioContext
      try {
        manualRecorderCtx = new Ctx({ sampleRate: 16000 })
      } catch {
        manualRecorderCtx = new Ctx()
      }
      if (manualRecorderCtx.state === 'suspended') {
        await manualRecorderCtx.resume().catch(() => {})
      }
      manualSource = manualRecorderCtx.createMediaStreamSource(s)
      manualSink = manualRecorderCtx.createGain()
      manualSink.gain.value = 0
      manualSink.connect(manualRecorderCtx.destination)

      manualProc = manualRecorderCtx.createScriptProcessor(2048, 1, 1)
      manualChunks = []
      const ratio = manualRecorderCtx.sampleRate / 16000
      let acc = 0

      manualProc.onaudioprocess = (ev) => {
        const input = ev.inputBuffer.getChannelData(0)
        if (Math.abs(ratio - 1) < 0.01) {
          manualChunks.push(new Float32Array(input))
          return
        }
        // 抗混叠均值积分降采样滤波器 (Boxcar Anti-Aliasing Filter)，消除跳点抽样导致的高频折叠失真
        const out: number[] = []
        while (acc < input.length) {
          const startIdx = Math.max(0, Math.floor(acc))
          const nextAcc = acc + ratio
          const endIdx = Math.min(input.length, Math.max(startIdx + 1, Math.ceil(nextAcc)))
          let sum = 0
          for (let k = startIdx; k < endIdx; k++) {
            sum += input[k]
          }
          out.push(sum / Math.max(1, endIdx - startIdx))
          acc = nextAcc
        }
        acc -= input.length
        if (out.length > 0) {
          manualChunks.push(new Float32Array(out))
        }
      }

      manualSource.connect(manualProc)
      manualProc.connect(manualSink)

      if (autoStopMs > 0) {
        if (enrollTimer) clearTimeout(enrollTimer)
        enrollTimer = window.setTimeout(async () => {
          const merged = mergeChunks(manualChunks)
          manualChunks = []
          await teardownManualRecorder()
          await onComplete(merged)
        }, autoStopMs)
      }
      return true
    } catch {
      await teardownManualRecorder()
      micState.value = 'error'
      showGentleNote('无法访问麦克风，请检查浏览器权限', 3000)
      return false
    }
  }

  function mergeChunks(chunks: Float32Array[]): Float32Array {
    const total = chunks.reduce((a, b) => a + b.length, 0)
    const out = new Float32Array(total)
    let off = 0
    for (const c of chunks) {
      out.set(c, off)
      off += c.length
    }
    return out
  }

  async function stopManualRecording(upload = true) {
    if (!manualRecording.value) return
    manualRecording.value = false
    const merged = mergeChunks(manualChunks)
    manualChunks = []
    await teardownManualRecorder()
    const restore = resumeHandsFree && upload
    resumeHandsFree = false
    if (upload && merged.length >= 3600) void uploadFloat32Utterance(merged, 'manual')
    else if (upload) showGentleNote('录音太短，请再说一次')
    if (restore && !disposed) handsFreeActive.value = await startSileroMicVad()
  }

  async function toggleManualRecording() {
    if (manualRecording.value) {
      await stopManualRecording(true)
      return
    }
    resumeHandsFree = handsFreeActive.value
    if (handsFreeActive.value) {
      handsFreeActive.value = false
      await destroySileroMicVad()
    }
    opts.onSpeechOnset()
    if (opts.isAiSpeaking?.() || opts.isAiThinking?.()) {
      opts.onBargeIn()
    }
    const ok = await captureFixedOrManual16k(async () => {}, 0)
    if (ok) {
      manualRecording.value = true
      showGentleNote('录音中 · 说完再点一次发送', 6000)
    } else if (resumeHandsFree && !disposed) {
      resumeHandsFree = false
      handsFreeActive.value = await startSileroMicVad()
    }
  }

  /**
   * 录制 4.2 秒舱内成员原声样本上传后端 3D-Speaker 建立/叠加声纹白名单（支持主驾 driver + 副驾旅伴 copilot 同车交互）
   */
  async function enrollDriverVoiceprint(role: 'driver' | 'copilot' | 'passenger' = 'driver', customLabel = '') {
    if (isEnrollingVoiceprint.value) return
    const wasHandsFree = handsFreeActive.value
    if (wasHandsFree) {
      handsFreeActive.value = false
      await destroySileroMicVad()
    }

    const roleTitle = role === 'copilot' ? '副驾旅伴' : role === 'passenger' ? '后排同行人' : '主驾车主'
    const assistantName = (opts.getAssistantName?.() || '小豆').trim() || '小豆'
    isEnrollingVoiceprint.value = true
    showGentleNote(`🎙️ 正在采集${roleTitle}声纹(4秒):请正常说一句“你好${assistantName}，咱们出发自驾啦”...`, 4800)

    const ok = await captureFixedOrManual16k(async (samples16k) => {
      try {
        const normalized = normalizeFarFieldFloat32(samples16k)
        const { utils: vadUtils } = getGlobalVad()
        const wavAb = vadUtils.encodeWAV(normalized, 1, 16000, 1, 16)
        const fd = new FormData()
        fd.append('file', new Blob([wavAb], { type: 'audio/wav' }), 'enroll.wav')
        fd.append('role', role)
        if (customLabel) fd.append('label', customLabel)
        const res = await fetch('/api/audio/voiceprint/enroll', { method: 'POST', body: fd })
        const data = await res.json()
        if (data.ok && data.voiceprint) {
          opts.onVoiceprintUpdated?.(data.voiceprint)
          showGentleNote(`✅ ${roleTitle}声纹已加入同行白名单！自动屏蔽车机音乐与导航播报`, 3500)
        } else {
          showGentleNote('未录到足够清晰人声，请靠近麦克风重试一次', 3200)
        }
      } catch {
        showGentleNote('声纹注册失败，请稍后重试', 2600)
      } finally {
        isEnrollingVoiceprint.value = false
        if (wasHandsFree) {
          handsFreeActive.value = true
          await startSileroMicVad()
        }
      }
    }, 4200)

    if (!ok) {
      isEnrollingVoiceprint.value = false
    }
  }

  function handleDeviceChange() {
    void refreshAudioDevices()
  }

  onMounted(() => {
    void refreshAudioDevices()
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.addEventListener) {
      navigator.mediaDevices.addEventListener('devicechange', handleDeviceChange)
    }
  })

  onBeforeUnmount(() => {
    disposed = true
    finalRequest?.abort()
    finalRequest = undefined
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.removeEventListener) {
      navigator.mediaDevices.removeEventListener('devicechange', handleDeviceChange)
    }
    if (noteTimer) clearTimeout(noteTimer)
    if (enrollTimer) clearTimeout(enrollTimer)
    void destroySileroMicVad()
    void teardownManualRecorder()
  })

  return {
    asrMode: browserAsr.mode,
    asrState: browserAsr.state,
    retryAsr: browserAsr.start,
    conversationMode,
    partial,
    nod,
    handsFreeActive,
    manualRecording,
    isUserSpeaking,
    isTranscribing,
    isEnrollingVoiceprint,
    micVolume,
    speechProbability,
    micState,
    micStatusNote,
    audioInputs,
    selectedMicDeviceId,
    refreshAudioDevices,
    selectMicDevice,
    toggleHandsFree,
    toggleManualRecording,
    enrollDriverVoiceprint,
  }
}
