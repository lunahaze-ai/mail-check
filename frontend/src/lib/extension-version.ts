export function newerExtension(latest:string, installed:string) {
  if (![latest, installed].every(v=>/^\d{1,5}(\.\d{1,5}){2,3}$/.test(v))) return false
  const current = installed.split(".").map(Number)
  const available = latest.split(".").map(Number)
  for (let i=0; i<4; i++) {
    const difference = (available[i] || 0) - (current[i] || 0)
    if (difference) return difference > 0
  }
  return false
}
