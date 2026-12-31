import { reactive } from 'vue'

export type ConversationMode = 'solo' | 'group' | 'quiet'

export function needsMoreSpeech(text: string) {
  return /(?:我想想|等一下我|那个|嗯|呃|然后|因为|如果|但是|还是|不对|我想|帮我|说错了|改去|改到|比如|还有|就是|去|到)[，。！？、…,.!?\s]*$/.test(text)
}

export function silenceWindow(text: string, voiced: number, pause: number, currentTail = false) {
  const base = Math.max(384, Math.min(800, pause + 192))
  if (needsMoreSpeech(text)) return Math.max(1248, base + 640)
  // Only shorten an unbroken, short conversational turn. A partial transcript
  // can acquire punctuation before the driver has finished a correction.
  if (currentTail && voiced >= 640 && voiced < 4000 && pause <= 320 &&
      !/改|换|取消|提醒|导航|目的地|途经|路线|记录|设置|静音|安静|不对|算了|去|开车|出发|停车|绕道|拍照/.test(text) &&
      /(?:[吗呢吧呀啊啦][。！？!?]?|[？?！!])\s*$/.test(text)) {
    return Math.max(320, Math.ceil((pause + 64) / 32) * 32)
  }
  if (/[？?！!]$/.test(text)) return 384
  return Math.max(base, voiced >= 4000 ? 736 : voiced >= 1800 ? 544 : 384)
}

export function speechRate(emotion: string, tired: boolean, pace: number) {
  if (emotion === 'warn') return 1
  if (tired || emotion === 'care') return 0.96
  const shift = Math.max(-0.025, Math.min(0.025, (pace - 4) * 0.015))
  return 1 + shift + (emotion === 'excited' ? 0.025 : 0)
}

// Per-tab timing. Only the pacing averages are saved, never audio or transcripts.
export const voiceTiming = reactive({
  id: '', end: 0, sent: 0, accepted: 0, played: 0,
  pause: 256, pace: 4, bargeMs: -1,
})
try {
  const [pause, pace] = JSON.parse(localStorage.getItem('voice-rhythm') || '[]')
  if (pause >= 192 && pause <= 608 && pace >= 2 && pace <= 7) Object.assign(voiceTiming, { pause, pace })
} catch {}

export function learnRhythm(text: string, duration: number, longestPause: number) {
  if (duration < 1400 || text.length < 4) return
  const speed = text.replace(/[^\w\u4e00-\u9fff]/g, '').length * 1000 / duration
  voiceTiming.pace = 0.8 * voiceTiming.pace + 0.2 * Math.max(2, Math.min(7, speed))
  voiceTiming.pause = 0.8 * voiceTiming.pause + 0.2 * Math.max(192, Math.min(608, longestPause))
  try { localStorage.setItem('voice-rhythm', JSON.stringify([voiceTiming.pause, voiceTiming.pace])) } catch {}
}
