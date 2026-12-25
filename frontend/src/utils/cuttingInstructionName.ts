// Only the prefix determines the suggested segment, thickness and material.
const STANDARD_NAME = /^[PSWLZ]([A-Z0-9]*?[A-Z])(\d{3})(.{2})/iu

export function parseCuttingInstructionFilename(value: unknown) {
  const filename = String(value || '').trim().split(/[\\/]/).pop() || ''
  const extensionIndex = filename.lastIndexOf('.')
  if (extensionIndex >= 0 && !/\.(GEN|TXT)$/i.test(filename)) return null
  const stem = extensionIndex >= 0 ? filename.slice(0, extensionIndex) : filename
  const match = STANDARD_NAME.exec(stem)
  if (!match) return null

  const [, segment, thicknessCode, material] = match
  const thickness = Number(thicknessCode) / 10
  if (!Number.isFinite(thickness) || thickness <= 0) return null

  return {
    intermediateProduct: segment.length <= 80 ? segment.toUpperCase() : '',
    thickness,
    material,
  }
}
