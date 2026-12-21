'use strict';
/* 2026-12-18 dev19：文档里 LaTeX 公式渲染第一步 —— 批量 KaTeX(LaTeX) → MathML。
 * 输入（stdin JSON）：["\\frac{a}{b}", ...]
 * 输出（stdout JSON）：[{ok:true, mathml:"<span class=katex><math ...>...</math></span>"} | {ok:false,error}]
 * 之后 Python 端用 Office 的 MML2OMML.XSL 把 <math> 转成 Word 原生 OMML。
 */
const fs = require('fs');
const path = require('path');

let katexPath = process.env.XH_KATEX_JS || '';
if (!katexPath) {
  const candidates = [
    path.join(__dirname, '..', '..', '..', 'vendor', 'katex', 'katex.min.js'),
    path.join(__dirname, '..', '..', '..', 'extension', 'vendor', 'katex', 'katex.min.js'),
  ];
  katexPath = candidates.find((p) => fs.existsSync(p)) || '';
}
let katex = null;
try { katex = require(katexPath); } catch (e) { katex = null; }
let input = [];
try { input = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { input = []; }
const out = (Array.isArray(input) ? input : []).map((tex) => {
  if (!katex) return { ok: false, error: 'katex_missing' };
  try {
    const html = katex.renderToString(String(tex), {
      displayMode: false, output: 'mathml', throwOnError: false, strict: false,
    });
    return { ok: true, mathml: html };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e).slice(0, 200) };
  }
});
process.stdout.write(JSON.stringify(out));
