#!/usr/bin/env node
/**
 * L2 回归入口。cases/badcase/ 没有 yaml 时直接跳过。
 *
 * promptfoo@0.125.1 对 `file://cases/badcase/*.yaml` 空目录只打警告，
 * 然后合成 1 条无断言空用例并记 PASS。这里在调用前提前返回，避免假绿。
 *
 *   node scripts/run-badcase.mjs --no-cache -o out/badcase.json
 */
import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const evalRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const caseDir = path.join(evalRoot, 'cases', 'badcase');
const names = fs.existsSync(caseDir) ? fs.readdirSync(caseDir) : [];
const yamlCount = names.filter((name) => name.endsWith('.yaml') || name.endsWith('.yml')).length;

if (!yamlCount) {
  console.log('eval/cases/badcase/ 下没有 yaml，跳过 L2 回归（避免空 glob 合成空用例假绿）。');
  process.exit(0);
}

const [major, minor, patch] = process.versions.node.split('.').map((part) => Number(part));
const nodeOk = major > 22 || (major === 22 && (minor > 22 || (minor === 22 && patch >= 0)));
if (!nodeOk) {
  console.error(
    `promptfoo@0.125.1 要求 Node >= 22.22.0，当前是 ${process.versions.node}。断言自测不依赖该版本。`,
  );
  process.exit(1);
}

const entry = path.join(evalRoot, 'node_modules', 'promptfoo', 'dist', 'src', 'entrypoint.js');
if (!fs.existsSync(entry)) {
  console.error('未找到 eval/node_modules/promptfoo。请先在 eval/ 执行 npm install。');
  process.exit(1);
}

const child = spawn(process.execPath, [entry, 'eval', '-c', 'promptfooconfig-badcase.yaml', ...process.argv.slice(2)], {
  cwd: evalRoot,
  stdio: 'inherit',
});
child.on('exit', (code, signal) => {
  if (signal) process.exit(1);
  process.exit(code ?? 1);
});
