/**
 * 是否是手机宽度。断点与样式里的一致（assets/css/main.css 的 767px）。
 *
 * 表格在手机上不渲染次要列：只靠样式把格子藏起来的话，表格仍会为这些列留出宽度，
 * 用户要在一片空白里横向滚动。
 */
export function useNarrowScreen(): Ref<boolean> {
  const narrow = ref(false)

  if (import.meta.client && typeof window.matchMedia === 'function') {
    const query = window.matchMedia('(max-width: 767px)')
    const update = () => {
      narrow.value = query.matches
    }
    update()
    onMounted(() => query.addEventListener('change', update))
    onUnmounted(() => query.removeEventListener('change', update))
  }

  return narrow
}
