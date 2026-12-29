export async function copyCode(code) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(code.textContent || '')
      return true
    }
  } catch {
    // Try copying a selection when the Clipboard API is denied.
  }

  const selection = document.getSelection()
  if (!selection) return false
  selection.selectAllChildren(code)
  try {
    if (document.execCommand?.('copy')) {
      selection.removeAllRanges()
      return true
    }
  } catch {
    // Leave the source selected for manual copying.
  }
  return false
}
