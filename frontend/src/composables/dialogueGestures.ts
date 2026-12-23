import type { Action } from '../components/bodyMotion'

export type MaoRequest = 'cover' | 'look_left' | 'look_right'
export function isMaoRequest(kind?: Gesture): kind is MaoRequest {
  return kind === 'cover' || kind === 'look_left' || kind === 'look_right'
}
export type Gesture = MaoRequest | Action | 'greeting' | 'special' | 'cancel'
export interface GestureEvent { kind: Gesture; seq: number; automatic?: boolean }

const gestures = ['cover', 'look_left', 'look_right', 'walk', 'spin', 'wave', 'greeting', 'special', 'cancel'] as const
export function isGesture(value: unknown): value is Gesture {
  return gestures.some(kind => kind === value)
}

// Only final transcripts and sentences reaching playback are used, never partial ASR.
function clean(text: string) {
  return text.replace(/^\(车主声音略显疲惫\)/, '').replace(/[\s，。！？,.!?、~～]/g, '')
}

export function requestGesture(text: string, name: string): Gesture | undefined {
  let line = clean(text)
  if (name && line.startsWith(name)) line = line.slice(name.length)
  if (/^(?:你好呀?|哈[喽啰罗]|嗨|早上好|晚上好|再见啦?|拜拜|回头见)(?:小豆|星愿|星瞳)?$/i.test(line)) return 'wave'
  line = line.replace(/^(?:星瞳|星愿|小豆|薇薇|诗乃|维塔|维多利亚)/, '')
  if (/^(?:你好呀?|哈[喽啰罗]|嗨|早上好|晚上好|再见啦?|拜拜|回头见)$/.test(line)) return 'wave'
  if (/(?:别|不要|不想|不用|停止|停下|取消|禁止)/.test(line)) return 'cancel'
  const command = line.replace(/^(?:请|来|麻烦)?(?:你)?(?:能不能|能|可不可以|可以)?(?:给我|给大家|帮我|给咱们)?(?:来|表演|展示)?(?:一个|一下)?/, '')
    .replace(/(?:给我看(?:看)?|给大家看|让我看看|看看|试试)?(?:好不好|可以吗|行吗|好吗|吧|呀|吗|呗|啦|啊)?$/, '')
  if (/^(?:转(?:个|一|两|几|1|2)?圈(?:圈)?|转一转|转个身|转身|原地转圈)$/.test(command)) return 'spin'
  if (/^(?:走(?:个|上)?(?:几|两|2|三|一)步(?:路)?|走一走|走走|走一圈|走路|走个秀)$/.test(command)) return 'walk'
  if (/^(?:挥(?:一|个|挥|一下)?手|招(?:一|个|招)?手|打(?:个|声)?招呼)$/.test(command)) return 'wave'
}

export function replyGesture(text: string): Action | MaoRequest | undefined {
  const line = clean(text)
  if (/(?:别|不|禁止|注意|小心|危险|建议|提醒|路线|路口|导航|前方|驾驶|车速)/.test(line)) return
  if (/我(?:都|有点|还真|也)?(?:害羞了|不好意思了|捂住脸|捂脸)/.test(line)) return 'cover'
  if (/(?:我|一起|咱们)(?:也|去|来|转头)?看(?:看|一眼)?(?:左|右)?(?:边|侧)?(?:车)?窗外/.test(line)) return line.includes('左') ? 'look_left' : 'look_right'
  if (/^(?:你好|哈喽|嗨呀?|早上好|晚上好|欢迎回来|好久不见|再见|拜拜|回头见)/.test(line) ||
      /我(?:来|给你|向你|跟你)?(?:挥挥手|挥个手|招招手|打个招呼)/.test(line)) return 'wave'
  if (/我(?:来|这就|给你|开心得|高兴得|忍不住|要)?(?:原地)?转(?:个|一|两)?圈|(?:太棒啦|耶|太好啦)(?:我们)?(?:终于)?(?:到啦|成功了|做到了)/.test(line)) return 'spin'
  if (/我(?:来|这就|给你|先)?(?:走两步|走几步|走一圈|走个秀)(?:给你看|给你瞧|啦|哦|吧|$)|我(?:先|来)去?探探路/.test(line)) return 'walk'
}
