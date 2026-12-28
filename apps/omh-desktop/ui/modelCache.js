// The adapter authorizes model switches per live handle. Only drafts share the
// profile's unscoped catalog. The caller clears this cache on every reconnect.
const key = c => c.id || ""
const lifetime = 60_000
const limit = 16

export function createModelCache(now = Date.now) {
  const entries = new Map()

  function load(c, refresh, fetcher) {
    const id = key(c)
    const previous = entries.get(id)
    if (previous?.pending && (!refresh || previous.refresh)) return previous.pending
    if (!refresh && previous?.expires > now()) return Promise.resolve(previous.data)

    // A new entry detaches the previous response, including across clear().
    const entry = { data: previous?.data ?? null, refresh }
    entries.delete(id)
    entries.set(id, entry)

    async function fetchOptions() {
      if (previous?.pending) {
        // A forced refresh must reach Hermes, but overlapping reads can also
        // overwrite the adapter's allowed routes in reverse completion order.
        await previous.pending.catch(() => {})
        if (entries.get(id) !== entry || key(c) !== id) throw Error("The model picker session changed.")
      }
      return fetcher()
    }

    entry.pending = fetchOptions().then(data => {
      entry.data = data
      entry.expires = now() + lifetime
      return data
    }).finally(() => {
      entry.pending = null
      if (entries.get(id) !== entry) return
      if (!entry.data) entries.delete(id)
      for (const [handle, item] of entries) {
        if (entries.size <= limit) break
        if (!item.pending && item !== entry) entries.delete(handle)
      }
    })
    return entry.pending
  }

  return {
    peek: c => entries.get(key(c))?.data ?? null,
    load,
    clear: () => entries.clear(),
  }
}
