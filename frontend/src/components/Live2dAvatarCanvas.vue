<script lang="ts">
export type AvatarModelId =
  | 'hiyori'
  | 'hoshino_ai'
  | 'senko'
  | 'mao_pro'
  | 'haru'
  | 'zhongli'
  | 'gongzi'
  | 'natori'
  | 'mark'
  | 'wanko'
  | 'moss_core'
  | 'ren'
  | 'rice'
  | 'enterprise'
  | 'belfast'
  | 'bismarck'
  | 'taihou'
  | 'laffey'
  | 'ayanami'
  | 'unicorn'
  | 'sirius'
  | 'yukikaze'
  | 'prinz_eugen'
  | 'atago'
  | 'akagi'
  | 'shinano'
  | 'cheshire'
  | 'formidable'
  | 'new_jersey'
  | 'shimakaze'
  | 'friedrich'
  | 'roon'
  | 'jean_bart'
  | 'richelieu'
  | 'ulrich'
  | 'vanguard'
  | 'helena'
  | 'suruga'
  | 'perseus'
  | 'kurisu'
  | 'firefly'
  | 'murasame'
  | 'nahida'

export type VoiceChoiceId = 'xiaoyi' | 'xiaoxiao' | 'xiaoni' | 'yunxi' | 'yunjian' | 'moss'
export type GestureName = 'greeting' | 'special'

export interface AvatarPreset {
  id: AvatarModelId
  name: string
  badge: string
  desc: string
  icon: string
  category: 'male' | 'female' | 'special'
  kind: 'live2d' | 'moss'
  url: string
  portraitRatio: number
  topOffsetRatio: number
  maxWidthFactor?: number
  forcePortraitZoom?: boolean
  recommendedVoice: VoiceChoiceId
}

export const AVATAR_PRESETS: AvatarPreset[] = [
  {
    id: 'natori',
    name: '名取飒马',
    badge: '西装绅士领航官',
    desc: 'Live2D官方旗舰男主 · 11套表情+8套绅士动作',
    icon: '🎩',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/natori/Natori.model3.json',
    portraitRatio: 0.52,
    topOffsetRatio: 0.03,
    recommendedVoice: 'yunjian',
  },
  {
    id: 'zhongli',
    name: '钟离先生',
    badge: '沉稳国风搭档',
    desc: '儒雅博学安全感拉满 · 配沉稳磁性男声',
    icon: '🐉',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/zhongli/zhonglicat.model3.json',
    portraitRatio: 1.05,
    topOffsetRatio: -0.14,
    maxWidthFactor: 0.92,
    forcePortraitZoom: true,
    recommendedVoice: 'yunjian',
  },
  {
    id: 'gongzi',
    name: '公子·达达利亚',
    badge: '飒爽热血兄弟',
    desc: '4K原画爽朗少年武人 · 陪你征服川藏雪山',
    icon: '🌊',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/gongzi/gongzi.model3.json',
    portraitRatio: 1.12,
    topOffsetRatio: -0.2,
    maxWidthFactor: 0.9,
    forcePortraitZoom: true,
    recommendedVoice: 'yunxi',
  },
  {
    id: 'mark',
    name: '阿凯 (Mark)',
    badge: '阳光卡通男孩',
    desc: '憨萌元气大男孩 · 6套活泼挥手点头动作',
    icon: '🧢',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/mark/Mark.model3.json',
    portraitRatio: 0.88,
    topOffsetRatio: 0.06,
    recommendedVoice: 'yunxi',
  },
  {
    id: 'ren',
    name: '连(Ren)',
    badge: '官方清冷学长',
    desc: 'Live2D 官方 Cubism 5 旗舰男模 · 5 套表情＋绅士动作',
    icon: '❄️',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/ren/Ren.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'yunjian',
  },
  {
    id: 'hiyori',
    name: '小豆 (桃濑日和)',
    badge: '邻家元气少女',
    desc: '温暖双马尾开衫少女 · 10套日常动作',
    icon: '🎀',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/hiyori/Hiyori.model3.json',
    portraitRatio: 0.53,
    topOffsetRatio: 0.04,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'hoshino_ai',
    name: '星野爱',
    badge: '星眸元气偶像',
    desc: '璀璨六芒星高光眼 · 爱心眼活力拉满',
    icon: '⭐',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/hoshino_ai/Hoshino_Ai.model3.json',
    portraitRatio: 0.54,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'senko',
    name: '仙狐小姐',
    badge: '治愈狐耳旅伴',
    desc: '毛茸茸金发狐耳 · 温柔解乏最治长途困倦',
    icon: '🦊',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/senko/senko.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'mao_pro',
    name: '星瞳 (Mao)',
    badge: '虹色魔法少女',
    desc: '4K原画 · 星星眼表情 + 五元音精细口型',
    icon: '🪄',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/mao_pro/mao_pro.model3.json',
    portraitRatio: 0.56,
    maxWidthFactor: 1.72,
    forcePortraitZoom: true,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'haru',
    name: '小春 (Haru)',
    badge: '知性温柔学姐',
    desc: '黑长直体贴学姐 · 8套细腻表情与互动',
    icon: '🌸',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/haru/Haru.model3.json',
    portraitRatio: 0.52,
    topOffsetRatio: 0.04,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'rice',
    name: '米娅(Rice)',
    badge: '官方呆萌学霸',
    desc: 'Live2D 官方示例少女 · 蓝帽水手服书卷气',
    icon: '📘',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/rice/Rice.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.1,
    maxWidthFactor: 1.6,
    forcePortraitZoom: true,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'enterprise',
    name: '企业 (Enterprise)',
    badge: '白鹰传奇航母',
    desc: '碧蓝航线超人气角色 · 银发配白头鹰相伴',
    icon: '🦅',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/enterprise/qiye_9.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'belfast',
    name: '贝尔法斯特',
    badge: '皇家优雅女仆长',
    desc: '银发女仆长 · 碧蓝航线人气顶流',
    icon: '🍵',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/belfast/beierfasite_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'bismarck',
    name: '俾斯麦',
    badge: '铁血冷艳旗舰',
    desc: '金发铁血领袖 · 气场全开的女王范',
    icon: '⚓',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/bismarck/bisimai_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'taihou',
    name: '大凤',
    badge: '红裙优雅歌姬',
    desc: '黑长直红裙美人 · 留声机旁的复古舞台',
    icon: '🌺',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/taihou/dafeng_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'laffey',
    name: '拉菲',
    badge: '兔耳瞌睡小可爱',
    desc: '兔耳白发小萝莉 · 软萌治愈系',
    icon: '🐰',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/laffey/lafei_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'ayanami',
    name: '绫波',
    badge: '白毛狐耳三无少女',
    desc: '白金长发狐耳 · 碧蓝航线御三家',
    icon: '⚡',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/ayanami/lingbo.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'unicorn',
    name: '独角兽',
    badge: '紫发害羞妹妹',
    desc: '紫色双马尾 · 碧蓝航线人气小可爱',
    icon: '🦄',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/unicorn/dujiaoshou_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'sirius',
    name: '天狼星',
    badge: '银发泳装骑士',
    desc: '银发赤瞳 · 皇家女仆骑士',
    icon: '🏖️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/sirius/tianlangxing_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'yukikaze',
    name: '雪风',
    badge: '红白狐耳瑞兽',
    desc: '丹凤眼＋油纸伞 · 幸运驱逐舰',
    icon: '🎐',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/yukikaze/xuefeng_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'prinz_eugen',
    name: '欧根亲王',
    badge: '微醺银发御姐',
    desc: '铁血重巡 · 慵懒迷人的酒窖场景',
    icon: '🍷',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/prinz_eugen/ougen_6.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'atago',
    name: '爱宕',
    badge: '温柔和风御姐',
    desc: '黑发兽耳 · 甜美姐姐系',
    icon: '🌸',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/atago/aidang_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'akagi',
    name: '赤城',
    badge: '红黑九尾妖狐',
    desc: '黑长直狐耳 · 重樱旗舰航母',
    icon: '🦊',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/akagi/chicheng_5.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'shinano',
    name: '信浓',
    badge: '月白慵懒狐娘',
    desc: '银发大狐尾 · 碧蓝航线人气航母',
    icon: '🌙',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/shinano/xinnong_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'cheshire',
    name: '柴郡',
    badge: '猫耳霓虹偶像',
    desc: '黑丝猫耳 · 霓虹舞台风',
    icon: '🐱',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/cheshire/chaijun_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'formidable',
    name: '可畏',
    badge: '皇家黑长直学霸',
    desc: '教室黑丝御姐 · 碧蓝航线超人气角色',
    icon: '📐',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/formidable/kewei_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'new_jersey',
    name: '新泽西',
    badge: '阳光沙滩牛仔',
    desc: '蓝发兔耳 · 海滩度假风',
    icon: '🏝️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/new_jersey/xinzexi_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'shimakaze',
    name: '岛风',
    badge: '兔耳元气酒保',
    desc: '超人气兔耳少女 · 霓虹酒吧场景',
    icon: '🐇',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/shimakaze/daofeng_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'friedrich',
    name: '腓特烈大帝',
    badge: '铁血女王陛下',
    desc: '黑色舰装 · 霸气御姐旗舰',
    icon: '👑',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/friedrich/feiteliedadi_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'roon',
    name: '罗恩',
    badge: '红裙钢琴大小姐',
    desc: '铁血重巡 · 优雅钢琴场景',
    icon: '🎹',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/roon/luoen_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'jean_bart',
    name: '让·巴尔',
    badge: '海盗风豪爽姐姐',
    desc: '棕发牛仔帽 · 自由鸢尾战列舰',
    icon: '🏴‍☠️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/jean_bart/rangbaer_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'richelieu',
    name: '黎塞留',
    badge: '鸢尾圣女',
    desc: '金发圣洁主教 · 自由鸢尾旗舰',
    icon: '🕊️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/richelieu/lisailiu_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'ulrich',
    name: '乌尔里希',
    badge: '银发赛车女王',
    desc: '铁血 UR · 赛车场霸气御姐',
    icon: '🏎️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/ulrich/wuerlixi_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'vanguard',
    name: '前卫',
    badge: '红沙发皇家淑女',
    desc: '白发骑士 · 皇家优雅下午茶',
    icon: '🛋️',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/vanguard/qianwei_2.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'helena',
    name: '海伦娜',
    badge: '蓝发海风少女',
    desc: '白裙蓝发 · 碧蓝航线人气轻巡',
    icon: '🌊',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/helena/hailunna_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'suruga',
    name: '骏河',
    badge: '圣诞兔耳战列',
    desc: '圣诞红裙 · 重樱战列舰',
    icon: '🎄',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/suruga/junhe_4.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'perseus',
    name: '英仙座',
    badge: '樱花和室治愈舰',
    desc: '粉发护士 · 皇家轻航',
    icon: '🌿',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/perseus/yingxianzuo_3.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'kurisu',
    name: '牧濑红莉栖',
    badge: '天才傲娇助手',
    desc: '《命运石之门》助手 · 10 表情＋20 动作',
    icon: '🧪',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/kurisu/Kurisu04.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'firefly',
    name: '流萤',
    badge: '星穹铁道美少女',
    desc: '银发机甲少女 · 11 表情＋Q 版萌态',
    icon: '🔥',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/firefly/firefly.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.05,
    maxWidthFactor: 1.4,
    forcePortraitZoom: true,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'murasame',
    name: '丛雨',
    badge: '千恋万花绿发巫女',
    desc: '薄荷长直发 · 8 套细腻表情',
    icon: '🌱',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/murasame/Murasame_Yukata.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'nahida',
    name: '纳西妲',
    badge: '小吉祥草王',
    desc: '白绿双马尾 · 10 套表情＋姿势切换',
    icon: '🍀',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/nahida/nahida.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'wanko',
    name: '汪仔 (柴犬)',
    badge: '呆萌护航柴犬',
    desc: '摇头晃脑会张嘴说话的吉祥物小柴犬',
    icon: '🐶',
    category: 'special',
    kind: 'live2d',
    url: '/models/live2d/wanko/Wanko.model3.json',
    portraitRatio: 0.96,
    topOffsetRatio: 0.08,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'moss_core',
    name: 'MOSS',
    badge: '量子领航核心',
    desc: '《流浪地球》红眼光学镜头 · 严寒险段护航',
    icon: '🔴',
    category: 'special',
    kind: 'moss',
    url: '',
    portraitRatio: 1,
    topOffsetRatio: 0,
    recommendedVoice: 'moss',
  },
]
</script>

<script setup lang="ts">
/**
 * PixiJS v7 + pixi-live2d-display (Cubism 4) 多角色原画级 2D 数字人渲染引擎：
 * - 100% 本地静态打包 42 款高颜值 Live2D 角色（官方 Cubism 示例 / 碧蓝航线 / 高人气原创同人）；
 * - 智能长宽比自适应半身构图 (同时适配全身立绘与半身/萌宠立绘，绝不裁脸或压扁)；
 * - 兼容标准口型 (ParamMouthOpenY)、大写参数 (PARAM_MOUTH_OPEN_Y) 与 Cubism Pro 五元音口型 (ParamA/I/U/E/O) 0ms 频谱同步。
 */
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { Suspension, currentMotion, motionFeed } from './phoneMotion'
import { DriveMotion, type DrivePulse } from './driveMotion'
import * as PIXI from 'pixi.js'
import { Live2DModel } from 'pixi-live2d-display-lipsyncpatch/cubism4'
import { MaoAttention, MaoMotion, maoStates, type MaoAction } from './maoMotion'
import type { MouthVowels } from '../composables/useTrailMateWs'

;(window as any).PIXI = PIXI
Live2DModel.registerTicker(PIXI.Ticker)

const props = defineProps<{
  parkingPose?: string
  allowImu?: boolean
  driveMotion?: DrivePulse | null
  avatarId: Exclude<AvatarModelId, 'moss_core'>
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  mouthOpen: number
  mouthVowels: MouthVowels
  micVolume?: number
  nod?: boolean
  quietMotion?: boolean
  allowAttention?: boolean
  cruising?: boolean
  expressionId?: string
}>()

const emit = defineEmits<{
  (e: 'stageTap', position: number): void
}>()

const hostRef = ref<HTMLDivElement | null>(null)
const isLoading = ref(true)
const renderError = ref(false)

let app: PIXI.Application | null = null
watch(() => [props.parkingPose, props.status], () => {
  if (app) app.ticker.maxFPS = props.parkingPose === 'rest' && props.status !== 'speaking' ? 10 : 0
})
let currentModel: any = null
let resizeObserver: ResizeObserver | null = null
let loadToken = 0

function fitModelHalfBody() {
  if (!app || !currentModel || !hostRef.value) return
  const preset = AVATAR_PRESETS.find((p) => p.id === props.avatarId) || AVATAR_PRESETS[0]
  const stageW = Math.max(240, hostRef.value.clientWidth)
  const stageH = Math.max(260, hostRef.value.clientHeight)

  currentModel.scale.set(1)
  const bounds = currentModel.getLocalBounds()
  const rawH = Math.max(100, bounds.height)
  const rawW = Math.max(100, bounds.width)
  const tallness = rawH / rawW

  const effectivePortraitRatio =
    !preset.forcePortraitZoom && tallness < 1.45 ? Math.max(0.88, preset.portraitRatio) : preset.portraitRatio
  const scaleByH = (stageH * 0.88) / (rawH * effectivePortraitRatio)
  const scaleByW = (stageW * (preset.maxWidthFactor || 1.16)) / rawW
  const finalScale = Math.min(scaleByH, scaleByW)

  // 用局部包围盒中心精准水平对齐，彻底消除不同画师画布原点偏移
  currentModel.scale.set(finalScale)
  const cx = bounds.x + bounds.width * 0.5
  const topY = bounds.y
  currentModel.x = stageW * 0.5 - cx * finalScale
  currentModel.y = stageH * preset.topOffsetRatio - topY * finalScale
}

function applyEmotionExpression(emotion: string) {
  if (!currentModel) return
  try {
    if (props.avatarId === 'mao_pro') {
      const expMap: Record<string, string> = {
        happy: 'exp_01',
        calm: 'exp_01',
        excited: 'exp_04',
        care: 'exp_05',
        thinking: 'exp_01',
        warn: 'exp_08',
      }
      currentModel.expression(expMap[emotion] || 'exp_01')
    } else if (props.avatarId === 'hoshino_ai') {
      if (emotion === 'excited') {
        currentModel.expression('xinxin.exp3.json')
      } else if (emotion === 'warn') {
        currentModel.expression('sq.exp3.json')
      }
    } else if (props.avatarId === 'haru') {
      const haruMap: Record<string, string> = {
        happy: 'F01',
        excited: 'F05',
        care: 'F02',
        thinking: 'F06',
        warn: 'F03',
        calm: 'F01',
      }
      currentModel.expression(haruMap[emotion] || 'F01')
    } else if (props.avatarId === 'zhongli') {
      if (emotion === 'warn') currentModel.expression('yansu')
      else if (emotion === 'excited') currentModel.expression('longjiao')
      else currentModel.expression('weixiao')
    } else if (props.avatarId === 'gongzi') {
      if (emotion === 'excited') currentModel.expression('star_eyes')
      else if (emotion === 'warn') currentModel.expression('hu')
      else currentModel.expression('xiao')
    } else if (props.avatarId === 'natori') {
      const natMap: Record<string, string> = {
        happy: 'Smile',
        excited: 'Surprised',
        care: 'Normal',
        warn: 'Angry',
        thinking: 'Normal',
        calm: 'Normal',
      }
      currentModel.expression(natMap[emotion] || 'Normal')
    } else if (props.avatarId === 'ren') {
      const renMap: Record<string, number> = { happy: 1, excited: 1, care: 4, warn: 3, thinking: 4, calm: 0 }
      currentModel.expression(renMap[emotion] ?? 0)
    } else if (props.avatarId === 'kurisu') {
      // 0 calm / 1 pleased / 2 thinking / 3 annoyed / 4 flustered / 5 working / 6 waiting / 7 alert / 8 soft / 9 proud
      const kMap: Record<string, number> = { happy: 1, excited: 9, care: 8, warn: 3, thinking: 2, calm: 0 }
      currentModel.expression(kMap[emotion] ?? 0)
    } else if (props.avatarId === 'firefly') {
      // 0 默认 / 4 笑眼 / 5 担忧 / 7 生气 / 8 大笑 / 10 害羞
      const fMap: Record<string, number> = { happy: 4, excited: 8, care: 10, warn: 7, thinking: 5, calm: 0 }
      currentModel.expression(fMap[emotion] ?? 0)
    } else if (props.avatarId === 'murasame') {
      // 0 脸黑 / 1 脸黑2 / 2 高光 / 3 流汗 / 4 脸红 / 5 苦眉 / 6 横眼 / 7 斜眼
      const mMap: Record<string, number> = { happy: 2, excited: 4, care: 5, warn: 6, thinking: 7, calm: 1 }
      currentModel.expression(mMap[emotion] ?? 1)
    } else if (props.avatarId === 'nahida') {
      // 0 发光 / 1 叶子 / 2-4 姿势 / 5 星星 / 6 泪 / 7 生气 / 8 脸红 / 9 黑
      const nMap: Record<string, number> = { happy: 5, excited: 0, care: 8, warn: 7, thinking: 9, calm: 1 }
      currentModel.expression(nMap[emotion] ?? 1)
    } else if (emotion === 'excited') {
      playGesture('special')
    }
  } catch {}
}

function pickMotionGroup(candidates: string[]): { group: string; index: number } | null {
  const defs = currentModel?.internalModel?.motionManager?.definitions || {}
  const groups = Object.keys(defs)
  for (const c of candidates) {
    if (!groups.includes(c)) continue
    const motions = defs[c] || []
    // 跳过空壳动作（如部分移植模型存在无文件占位项）
    const validIdx = motions.findIndex((m: any) => !!m)
    if (validIdx >= 0 && motions[validIdx]) return { group: c, index: validIdx }
  }
  return null
}

/** 新版 Cubism Core 6 将 renderOrders 移到了 Model 根节点，这里兼容老版 SDK 封装读取路径 */
function patchCubismCore6RenderOrders(model: any) {
  const proto = model?.internalModel?.coreModel?.constructor?.prototype
  if (!proto || proto.__tmRenderOrdersPatched) return
  const orig = proto.getDrawableRenderOrders
  proto.getDrawableRenderOrders = function () {
    return this._model?.drawables?.renderOrders ?? this._model?.renderOrders ?? orig.call(this)
  }
  proto.__tmRenderOrdersPatched = true
}

async function playGesture(kind: GestureName) {
  if (!currentModel) return
  try {
    switch (props.avatarId) {
      case 'mao_pro': {
        if (props.quietMotion) return
        mao.play()
        if (kind === 'special') {
          currentModel.expression('exp_04')
          await currentModel.motion('', 3 + Math.floor(Math.random() * 3))
        } else {
          currentModel.expression('exp_02')
          await currentModel.motion('', Math.floor(Math.random() * 3))
          setTimeout(() => applyEmotionExpression(props.emotion), 1600)
        }
        break
      }
      case 'hoshino_ai': {
        currentModel.expression(kind === 'special' ? 'xinxin.exp3.json' : 'zs1.exp3.json')
        await currentModel.motion('', 0)
        break
      }
      case 'senko': {
        if (kind === 'special') {
          await currentModel.motion('Taphead', 0)
        } else {
          await currentModel.motion('Tap', 0)
        }
        break
      }
      case 'haru': {
        currentModel.expression(kind === 'special' ? 'F05' : 'F01')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 4))
        break
      }
      case 'wanko': {
        await currentModel.motion('TapBody', kind === 'special' ? 1 : 0)
        break
      }
      case 'zhongli': {
        currentModel.expression(kind === 'special' ? 'longjiao' : 'weixiao')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 3))
        break
      }
      case 'gongzi': {
        currentModel.expression(kind === 'special' ? 'star_eyes' : 'xingfen')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 3))
        break
      }
      case 'natori': {
        currentModel.expression(kind === 'special' ? 'Smile' : 'Normal')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 5))
        break
      }
      case 'mark': {
        await currentModel.motion('Idle', Math.floor(Math.random() * 6))
        break
      }
      case 'ren': {
        currentModel.expression(kind === 'special' ? 1 : 2)
        await currentModel.motion('TapBody', kind === 'special' ? 1 : 0)
        setTimeout(() => applyEmotionExpression(props.emotion), 1800)
        break
      }
      case 'kurisu': {
        if (kind === 'special') {
          currentModel.expression(9)
          await currentModel.motion('Pleased', 0)
        } else {
          currentModel.expression(1)
          await currentModel.motion('hello', 0)
        }
        setTimeout(() => applyEmotionExpression(props.emotion), 1800)
        break
      }
      case 'firefly': {
        if (kind === 'special') {
          currentModel.expression(8)
          await currentModel.motion('表情组', 1)
        } else {
          currentModel.expression(4)
          await currentModel.motion('Tick2', 0)
        }
        setTimeout(() => applyEmotionExpression(props.emotion), 1800)
        break
      }
      case 'murasame':
      case 'nahida': {
        // 无骨骼动作组，用表情做可感知的招呼/卖萌反馈
        applyEmotionExpression(kind === 'special' ? 'excited' : 'happy')
        setTimeout(() => applyEmotionExpression(props.emotion), 1600)
        break
      }
      case 'hiyori':
      default: {
        const preferred =
          kind === 'special'
            ? ['TapBody', 'touch_special', 'touch_body', 'expression', '表情组', 'Pleased', 'giggle', 'hello', 'touch_head', 'main_1', 'Tick2', 'Idle', 'idle']
            : ['Idle', 'idle', 'Tick2', 'Posture', 'nod', 'TapBody', 'touch_body', 'main_1', 'login', 'home']
        const picked = pickMotionGroup(preferred)
        if (picked) {
          await currentModel.motion(picked.group, kind === 'special' ? 0 : Math.floor(Math.random() * 4))
        }
        break
      }
    }
  } catch {}
}

function bindLive2dRealtimeHooks(model: any) {
  const internal = model.internalModel
  if (!internal || !internal.coreModel) return
  const core = internal.coreModel

  const paramIds: string[] = Array.isArray(core._parameterIds) ? core._parameterIds : []
  const pickParam = (a: string, b: string) => (paramIds.includes(a) ? a : paramIds.includes(b) ? b : '')

  const hasProVowels = paramIds.includes('ParamA') && paramIds.includes('ParamO')
  const mouthOpenParam = pickParam('ParamMouthOpenY', 'PARAM_MOUTH_OPEN_Y')
  const mouthFormParam = pickParam('ParamMouthForm', 'PARAM_MOUTH_FORM')
  const mouthUpParam = pickParam('ParamMouthUp', 'PARAM_MOUTH_UP')
  const cheekParam = pickParam('ParamCheek', 'PARAM_CHEEK')
  const angleZParam = pickParam('ParamAngleZ', 'PARAM_ANGLE_Z')
  const angleYParam = pickParam('ParamAngleY', 'PARAM_ANGLE_Y')
  const suspension = new Suspension()
  const inertia = new DriveMotion()
  const bodyZ = pickParam('ParamBodyAngleZ', 'PARAM_BODY_ANGLE_Z')
  const bodyY = pickParam('ParamBodyAngleY', 'PARAM_BODY_ANGLE_Y')
  const brows = [pickParam('ParamBrowLY', 'PARAM_BROW_L_Y'), pickParam('ParamBrowRY', 'PARAM_BROW_R_Y')].filter(Boolean)
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
  const add = (id: string, value: number, limit: number) => {
    if (!id) return
    const base = core.getParameterValueById(id) || 0
    core.setParameterValueById(id, Math.max(-limit, Math.min(limit, base + value)))
  }
  const hasEyeSmile = paramIds.includes('ParamEyeLSmile')

  const eyeParams = [pickParam('ParamEyeLOpen', 'PARAM_EYE_L_OPEN'), pickParam('ParamEyeROpen', 'PARAM_EYE_R_OPEN')].filter(Boolean)
  let welcomeStart = 0
  let smoothTiltZ = 0
  let smoothNodY = 0

  internal.on('beforeModelUpdate', () => {
    const speaking = props.status === 'speaking' || props.mouthOpen > 0.03
    const openVal = Math.min(1, props.mouthOpen * 1.32)
    const mood = props.quietMotion ? undefined : props.expressionId
    const smile = mood === 'sad' ? -0.45 : mood === 'serious' || mood === 'cool' ? 0 :
      mood === 'shy' ? 0.32 : mood === 'joy' || mood === 'playful' ? 0.95 : 0.72

    if (hasProVowels) {
      if (speaking) {
        core.setParameterValueById('ParamA', Math.min(1, props.mouthVowels.aa * 1.35))
        core.setParameterValueById('ParamI', Math.min(1, props.mouthVowels.ih * 1.25))
        core.setParameterValueById('ParamU', Math.min(1, props.mouthVowels.ou * 1.25))
        core.setParameterValueById('ParamE', Math.min(1, props.mouthVowels.ee * 1.3))
        core.setParameterValueById('ParamO', Math.min(1, props.mouthVowels.oh * 1.3))
      } else {
        core.setParameterValueById('ParamA', 0)
        core.setParameterValueById('ParamI', 0)
        core.setParameterValueById('ParamU', 0)
        core.setParameterValueById('ParamE', 0)
        core.setParameterValueById('ParamO', 0)
      }
      if (mouthUpParam && props.emotion !== 'warn') {
        core.setParameterValueById(mouthUpParam, Math.max(0, smile * .9))
      }
    }

    if (mouthOpenParam) {
      core.setParameterValueById(mouthOpenParam, speaking ? openVal : 0)
      if (mouthFormParam) {
        const spreadVsRound =
          props.mouthVowels.ee + props.mouthVowels.ih - (props.mouthVowels.ou + props.mouthVowels.oh) * 0.9
        const baseSmile = props.emotion === 'warn' ? -0.1 : smile
        const form = speaking ? Math.max(-0.45, Math.min(1, baseSmile * 0.65 + spreadVsRound * 0.6)) : baseSmile
        core.setParameterValueById(mouthFormParam, form)
      }
    }

    if (cheekParam) {
      const cheekTarget = mood === 'shy' ? 1 : props.emotion === 'excited' || props.emotion === 'happy' ? 0.65 : 0.35
      core.setParameterValueById(cheekParam, cheekTarget)
    }
    if (hasEyeSmile && props.avatarId === 'hiyori') {
      const eyeSmile = props.emotion === 'excited' ? 0.48 : props.emotion === 'happy' ? 0.25 : 0.08
      core.setParameterValueById('ParamEyeLSmile', eyeSmile)
      core.setParameterValueById('ParamEyeRSmile', eyeSmile)
    }

    let targetZ = 0
    let targetY = 0
    if (props.status === 'listening') {
      targetZ = 8 + (props.micVolume || 0) * 5
      targetY = props.nod ? -5 : 4
    } else if (props.status === 'thinking' || props.emotion === 'thinking') {
      targetZ = -11
      targetY = 6
    } else if (speaking) {
      const t = performance.now() * 0.008
      const energy = props.emotion === 'care' ? 0.45 : props.emotion === 'excited' ? 1.2 : 1
      targetY = Math.sin(t * 1.2) * openVal * 7 * energy
      targetZ = Math.cos(t * 0.75) * openVal * 5 * energy + (props.emotion === 'care' ? 3 : 0)
    }

    if (props.status === 'idle' || speaking) {
      if (mood === 'shy') { targetZ += 9; targetY -= 7 }
      if (mood === 'sad') targetY -= 9
      if (mood === 'cool') targetY += 6
      if (mood === 'playful' || mood === 'sweet') targetZ -= 7
    }

    if (props.parkingPose !== 'welcome') welcomeStart = 0
    if (props.parkingPose === 'welcome' && !welcomeStart) welcomeStart = performance.now()
    if (!speaking && props.status !== 'thinking' && props.status !== 'listening') {
      const seconds = performance.now() / 1000
      if (props.parkingPose === 'rest') {
        for (const eye of eyeParams) core.setParameterValueById(eye, 0.06)
        targetY = -12 + 1.4 * Math.sin(seconds * 1.45)
        targetZ = -7
      } else if (props.parkingPose === 'wait') {
        targetZ = 5 * Math.sin(seconds * 0.7)
        targetY = 2 + 3 * Math.cos(seconds * 0.48)
      } else if (welcomeStart) {
        const t = (performance.now() - welcomeStart) / 1000
        targetY = 12 * Math.sin(t * 6) * Math.exp(-t * 0.9)
        targetZ = 7 * Math.exp(-t * 0.75)
      }
    }

    smoothTiltZ += (targetZ - smoothTiltZ) * 0.14
    smoothNodY += (targetY - smoothNodY) * 0.16

    if (angleZParam && Math.abs(smoothTiltZ) > 0.15) {
      const curZ = core.getParameterValueById(angleZParam) || 0
      core.setParameterValueById(angleZParam, Math.max(-30, Math.min(30, curZ + smoothTiltZ)))
    }
    if (angleYParam && Math.abs(smoothNodY) > 0.15) {
      const curY = core.getParameterValueById(angleYParam) || 0
      core.setParameterValueById(angleYParam, Math.max(-30, Math.min(30, curY + smoothNodY)))
    }
    if (model === currentModel && props.avatarId === 'mao_pro') {
      const now = performance.now()
      const blocked = !props.allowAttention || props.quietMotion || props.emotion === 'warn' ||
        props.parkingPose || document.hidden || speaking || mao.active ||
        internal.motionManager.state.currentGroup === '' || now < pointerUntil
      attention.update(core, now, blocked ? undefined : props.status, !!props.cruising)
      mao.update(core, now)
    }

    // Keep the immediate physical response small even when gestures are suppressed.
    const frameTime = performance.now()
    const still = (!!props.parkingPose && !motionFeed.preview) || document.hidden || reduced.matches || props.emotion === 'warn'
    const forces = !still && props.allowImu ? currentMotion(frameTime) : undefined
    const body = suspension.sample(frameTime, forces)
    inertia.receive(props.driveMotion, frameTime, still || !!body)
    const fallback = inertia.sample(frameTime, still || !!body || !props.driveMotion)
    const movement = body || fallback
    if (movement) {
      const gain = props.quietMotion ? 0.38 : 1
      add(bodyZ, movement.roll * 4 * gain, 10)
      add(bodyY, movement.pitch * 4 * gain, 10)
      add(angleZParam, (body?.headRoll ?? movement.roll) * 5 * gain, 30)
      add(angleYParam, (body?.headPitch ?? movement.pitch) * 6 * gain, 30)
      if ((body ? movement.pitch < -0.35 : props.driveMotion?.kind === 'brake') && movement.pitch < 0 && !speaking) {
        for (const brow of brows) add(brow, -movement.pitch * 0.25 * gain, 1)
      }
    }
  })
}

const mao = new MaoMotion()
const attention = new MaoAttention()
function playMao(action?: MaoAction) {
  attention.reset()
  if (!action || props.quietMotion || props.emotion === 'warn' || props.parkingPose === 'rest') {
    mao.play()
    return
  }
  if (props.avatarId !== 'mao_pro' || !currentModel || isLoading.value) return
  currentModel.internalModel.motionManager.stopAllMotions()
  applyEmotionExpression(props.emotion)
  mao.play(action)
}
watch(() => props.expressionId, id => playMao(maoStates[id || '']))
watch(() => props.quietMotion || props.emotion === 'warn' || props.parkingPose === 'rest', blocked => {
  if (blocked) mao.play()
})

function disposeLive2d(model: any) {
  // The bundled Cubism renderer releases a clipping manager even for maskless models.
  const renderer = model.internalModel?.renderer
  if (renderer && !renderer._clippingManager) renderer._clippingManager = { release() {} }
  model.destroy()
}

async function loadLive2dPreset(presetId: Exclude<AvatarModelId, 'moss_core'>) {
  if (!app) return
  mao.play()
  const token = ++loadToken
  const preset = AVATAR_PRESETS.find((p) => p.id === presetId) || AVATAR_PRESETS[0]

  isLoading.value = true
  renderError.value = false

  try {
    const model = await Live2DModel.from(preset.url, {
      autoHitTest: false,
      autoFocus: false,
    })

    if (token !== loadToken || !app) {
      disposeLive2d(model)
      return
    }

    if (currentModel) {
      app.stage.removeChild(currentModel)
      disposeLive2d(currentModel)
      currentModel = null
    }

    patchCubismCore6RenderOrders(model)
    currentModel = model
    app.stage.addChild(model as any)
    fitModelHalfBody()
    bindLive2dRealtimeHooks(model)
    applyEmotionExpression(props.emotion)

    isLoading.value = false
    if (presetId === 'mao_pro') playMao(maoStates[props.expressionId || ''])
    else if (!props.quietMotion) playGesture('greeting')
  } catch (error) {
    if (import.meta.env.DEV) console.warn('Live2D preset', presetId, error)
    if (token === loadToken) {
      isLoading.value = false
      renderError.value = true
    }
  }
}

function handleTap(ev: MouseEvent) {
  const rect = hostRef.value?.getBoundingClientRect()
  emit('stageTap', rect?.width ? (ev.clientX - rect.left) / rect.width : .5)
}

let pointerUntil = 0
function handlePointerMove(ev: PointerEvent) {
  pointerUntil = performance.now() + 1800
  if (!currentModel || !hostRef.value) return
  const rect = hostRef.value.getBoundingClientRect()
  const x = ev.clientX - rect.left
  const y = ev.clientY - rect.top
  try {
    currentModel.focus(x, y)
  } catch {}
}

function initPixiStage() {
  const el = hostRef.value
  if (!el) return

  const w = Math.max(240, el.clientWidth)
  const h = Math.max(260, el.clientHeight)

  try {
    app = new PIXI.Application({
      width: w,
      height: h,
      backgroundAlpha: 0,
      antialias: true,
      autoDensity: true,
      resolution: Math.min(window.devicePixelRatio || 1, 2),
    })
    app.ticker.maxFPS = props.parkingPose === 'rest' ? 10 : 0
    el.appendChild(app.view as HTMLCanvasElement)
  } catch {
    isLoading.value = false
    renderError.value = true
    return
  }

  resizeObserver = new ResizeObserver(() => {
    requestAnimationFrame(() => {
      if (!hostRef.value || !app) return
      const nw = Math.max(200, hostRef.value.clientWidth)
      const nh = Math.max(200, hostRef.value.clientHeight)
      app.renderer.resize(nw, nh)
      fitModelHalfBody()
    })
  })
  resizeObserver.observe(el)
}

watch(
  () => props.avatarId,
  (id) => {
    loadLive2dPreset(id)
  },
)

watch(
  () => props.emotion,
  (emo) => {
    applyEmotionExpression(emo)
  },
)

defineExpose({
  playMao,
  playGesture,
})

onMounted(() => {
  initPixiStage()
  if (!renderError.value) {
    loadLive2dPreset(props.avatarId)
  }
})

onUnmounted(() => {
  loadToken++
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (currentModel) {
    // Cubism 缓存的是当前 WebGL 上下文的着色器。无蒙版模型重新挂载时不会自行清空缓存。
    try {
      currentModel.internalModel.renderer.constructor.doStaticRelease()
    } catch {}
    try {
      if (app) app.stage.removeChild(currentModel)
      disposeLive2d(currentModel)
    } catch {}
    currentModel = null
  }
  if (app) {
    try {
      app.destroy(true)
    } catch {}
    app = null
  }
})
</script>

<template>
  <div
    ref="hostRef"
    class="live2d-canvas-host"
    @pointermove="handlePointerMove"
    @click="handleTap"
  >
    <div v-if="isLoading" class="loading-pill">
      <span class="spinner-dot"></span>
      <span>加载离线原画 Live2D 旅伴...</span>
    </div>
    <div v-else-if="renderError" class="fallback-pill">
      Live2D 渲染待机 · 语音护航在线
    </div>
  </div>
</template>

<style scoped>
.live2d-canvas-host {
  position: relative;
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  z-index: 1;
}

.live2d-canvas-host :deep(canvas) {
  width: 100% !important;
  height: 100% !important;
  display: block;
  filter: drop-shadow(0 10px 26px rgba(0, 0, 0, 0.55));
}

.loading-pill,
.fallback-pill {
  position: absolute;
  top: 42%;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 14px;
  border-radius: 99px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid rgba(45, 212, 191, 0.38);
  color: #99f6e4;
  font-size: 12px;
  font-weight: 600;
  pointer-events: none;
}

.spinner-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #2dd4bf;
  animation: pulseGlow 0.9s infinite alternate;
}

@keyframes pulseGlow {
  from {
    opacity: 0.35;
    transform: scale(0.85);
  }
  to {
    opacity: 1;
    transform: scale(1.2);
  }
}
</style>
