import type { ObjectDirective } from 'vue'

const dispose = new WeakMap<HTMLElement, () => void>()

// Move one painted backdrop. Measurements only run after a selection or a layout change.
export const rail: ObjectDirective<HTMLElement> = {
  mounted(root) {
    root.classList.add('ui-rail')
    let frame = 0
    let observed = new Set<Element>()
    const resize = new ResizeObserver(schedule)
    function navigate(event: KeyboardEvent) {
      if (event.altKey || event.ctrlKey || event.metaKey || event.defaultPrevented) return
      const target = event.target
      if (!(target instanceof HTMLButtonElement) || target.parentElement !== root) return
      const items = [...root.querySelectorAll<HTMLButtonElement>(':scope > button:enabled')].filter(
        (button) => button.offsetWidth && button.offsetHeight,
      )
      const index = items.indexOf(target)
      if (index < 0 || items.length < 2) return
      const vertical = items[0].offsetLeft === items[1].offsetLeft
      let next: number
      if (event.key === 'Home') next = 0
      else if (event.key === 'End') next = items.length - 1
      else if (event.key === (vertical ? 'ArrowDown' : 'ArrowRight')) next = (index + 1) % items.length
      else if (event.key === (vertical ? 'ArrowUp' : 'ArrowLeft'))
        next = (index + items.length - 1) % items.length
      else return
      event.preventDefault()
      items[next].focus()
    }
    function schedule() {
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        if (!root.classList.contains('ui-rail')) root.classList.add('ui-rail')
        // A sibling changing width can move the mark even if the active item never resizes.
        const children = new Set(root.children)
        for (const child of observed) if (!children.has(child)) resize.unobserve(child)
        for (const child of children) if (!observed.has(child)) resize.observe(child)
        observed = children
        const item = [
          ...root.querySelectorAll<HTMLElement>(
            ':scope > button:is(.active,.on,[aria-pressed="true"],[aria-current="page"],[aria-selected="true"])',
          ),
        ].find((button) => button.offsetWidth && button.offsetHeight)
        if (!item) {
          delete root.dataset.marked
          return
        }
        const x = item.offsetLeft
        const y = item.offsetTop
        const w = item.offsetWidth
        const h = item.offsetHeight
        root.style.setProperty('--mark-x', x + 'px')
        root.style.setProperty('--mark-y', y + 'px')
        root.style.setProperty('--mark-w', w + 'px')
        root.style.setProperty('--mark-h', h + 'px')
        root.dataset.marked = ''
      })
    }
    resize.observe(root)
    root.addEventListener('keydown', navigate)
    window.addEventListener('resize', schedule)
    const changes = new MutationObserver(schedule)
    changes.observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['aria-pressed', 'aria-current', 'aria-selected', 'class', 'hidden'],
    })
    schedule()
    dispose.set(root, () => {
      changes.disconnect()
      resize.disconnect()
      cancelAnimationFrame(frame)
      root.removeEventListener('keydown', navigate)
      window.removeEventListener('resize', schedule)
    })
  },
  unmounted(root) {
    dispose.get(root)?.()
    dispose.delete(root)
  },
}
