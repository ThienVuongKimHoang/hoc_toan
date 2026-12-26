// Phát âm bằng giọng có sẵn của trình duyệt (Web Speech API)
export function speak(text, rate = 0.85) {
  if (!window.speechSynthesis || !text) return
  window.speechSynthesis.cancel()
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'en-US'
  u.rate = rate
  window.speechSynthesis.speak(u)
}
