'use strict';
const el = id => document.getElementById(id);
const message = text => { el('message').textContent = text || ''; };
async function post(path, body = {}) {
  const response = await fetch(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '요청 실패 / 请求失败');
  return result;
}
async function poll(task, ms) {
  for (;;) {
    try { if (!document.hidden) await task(); }
    catch (error) { message(error.message); }
    await new Promise(resolve => setTimeout(resolve, ms));
  }
}
