import { copyFileSync, existsSync, mkdirSync } from 'node:fs'
import { resolve } from 'node:path'

const root = resolve('../data/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue')
const files = ['tokens.txt', 'model.int8.onnx']
if (files.every(file => existsSync(resolve(root, file)))) {
  mkdirSync('public/asr', { recursive: true })
  for (const file of files) copyFileSync(resolve(root, file), 'public/asr/' + file)
}
