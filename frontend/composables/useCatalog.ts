/**
 * 地区清单与目标货币清单：查询页要用的两份基础数据。
 *
 * 任何一份取不到都不影响另一份：地区取不到就没有查询表单（给重试入口），货币取不到时
 * 让用户直接填三位代码，由服务端校验。
 */

import { ref } from 'vue'

import type { CurrencyList, StorefrontList, StorefrontView } from '~/types/api'
import type { ApiError } from '~/utils/api'

export function useCatalog() {
  const api = useApiClient()
  const storefronts = ref<StorefrontView[]>([])
  const currencies = ref<CurrencyList | null>(null)
  const loading = ref(false)
  const storefrontsError = ref<ApiError | null>(null)
  const currenciesError = ref<ApiError | null>(null)

  async function load(): Promise<void> {
    loading.value = true
    const [list, money] = await Promise.allSettled([
      api.get<StorefrontList>('/storefronts'),
      api.get<CurrencyList>('/currencies'),
    ])
    if (list.status === 'fulfilled') {
      storefronts.value = list.value.items
      storefrontsError.value = null
    } else {
      storefrontsError.value = list.reason
    }
    if (money.status === 'fulfilled') {
      currencies.value = money.value
      currenciesError.value = null
    } else {
      currenciesError.value = money.reason
    }
    loading.value = false
  }

  return { storefronts, currencies, loading, storefrontsError, currenciesError, load }
}
