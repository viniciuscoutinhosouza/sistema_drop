// Integração com o QZ Tray (agente local de impressão) — envia ZPL cru e PDF direto p/ a impressora
// escolhida, sem caixa de diálogo. O QZ roda no PC de despacho (wss://localhost).
// Fase 2 (ADR-0041): assinatura por CERTIFICADO = silêncio desde o 1º print. O site busca o cert
// público (/api/v1/qz/certificate) e assina cada requisição (/api/v1/qz/sign). Se a impressão
// silenciosa não estiver ativada (cert ausente) → rejeita → QZ cai no modo NÃO-assinado da Fase 1
// (diálogo "permitir" uma vez), zero-regressão. Endpoints públicos (servem tela interna + link externo).
//
// LGPD: NUNCA logar o payload (ZPL/base64 da etiqueta/DANFE levam dados do comprador) — o toSign vai
// direto ao /sign, sem passar por console.
import { ref } from 'vue'

import qz from 'qz-tray'

const connected = ref(false)
const printers = ref([])
let connecting = null
let securityWired = false

// Liga as promessas de segurança do QZ (cert + assinatura) UMA vez, antes de conectar.
function wireSecurity() {
  if (securityWired) return
  securityWired = true
  qz.security.setCertificatePromise((resolve, reject) => {
    fetch('/api/v1/qz/certificate')
      .then((r) => r.json())
      .then((j) => (j && j.certificate ? resolve(j.certificate) : reject()))
      .catch(() => reject())
  })
  qz.security.setSignatureAlgorithm('SHA512')
  qz.security.setSignaturePromise((toSign) => (resolve, reject) => {
    fetch('/api/v1/qz/sign', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request: toSign }),
    })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((j) => resolve(j.signature))
      .catch(() => reject())
  })
}

async function connect() {
  wireSecurity()
  try {
    if (qz.websocket.isActive()) { connected.value = true; return true }
  } catch { /* ignore */ }
  if (connecting) return connecting
  connecting = qz.websocket.connect({ retries: 1, delay: 1 })
    .then(() => { connected.value = true; return true })
    .catch(() => { connected.value = false; return false })
    .finally(() => { connecting = null })
  return connecting
}

async function listPrinters() {
  if (!await connect()) return []
  try { printers.value = await qz.printers.find(); return printers.value }
  catch { return [] }
}

async function printRaw(printer, data) {
  if (!printer) throw new Error('Impressora não definida')
  if (!await connect()) throw new Error('QZ Tray não conectado — abra o QZ Tray no PC de despacho')
  const cfg = qz.configs.create(printer)
  await qz.print(cfg, [{ type: 'raw', format: 'command', flavor: 'plain', data }])
}

async function printPdfBase64(printer, base64, size = 'a4') {
  if (!printer) throw new Error('Impressora não definida')
  if (!await connect()) throw new Error('QZ Tray não conectado — abra o QZ Tray no PC de despacho')
  const opts = size === '10x15'
    ? { size: { width: 10, height: 15 }, units: 'cm', scaleContent: true, rasterize: false }
    : { size: { width: 21, height: 29.7 }, units: 'cm', scaleContent: true, rasterize: false }
  const cfg = qz.configs.create(printer, opts)
  await qz.print(cfg, [{ type: 'pixel', format: 'pdf', flavor: 'base64', data: base64 }])
}

async function printHtml(printer, html, size = 'a4') {
  if (!printer) throw new Error('Impressora não definida')
  if (!await connect()) throw new Error('QZ Tray não conectado — abra o QZ Tray no PC de despacho')
  const opts = size === '10x15'
    ? { size: { width: 10, height: 15 }, units: 'cm', scaleContent: true }
    : { size: { width: 21, height: 29.7 }, units: 'cm', scaleContent: true }
  const cfg = qz.configs.create(printer, opts)
  await qz.print(cfg, [{ type: 'pixel', format: 'html', flavor: 'plain', data: html }])
}

function disconnect() {
  try { if (qz.websocket.isActive()) qz.websocket.disconnect() } catch { /* ignore */ }
  connected.value = false
}

function isActive() {
  try { return qz.websocket.isActive() } catch { return false }
}

export function useQz() {
  return { connected, printers, connect, listPrinters, printRaw, printPdfBase64, printHtml, disconnect, isActive }
}
