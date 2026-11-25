# POC 最小测试样例

M0 技术可行性验证留下的页面样例，供解析器、价格解析和商品匹配的测试使用。结论见 `docs/poc/m0-report.md`。

## 真实页面裁剪（2026-11-24 抓取）

由 `backend/scripts/poc/extract_fixture.py` 从原始页面裁出，只保留两部分：内嵌 JSON 中与应用标题、
内购标志、Information 区块有关的节点，以及 Information 列表中内购条目的 DOM 片段。类名未做改动。
完整原始页面不入库。未注明应用的都是 Juno: New Origins（`id6475594930`）。

### 价格格式

| 文件 | 地区 | 要点 |
| --- | --- | --- |
| `juno_us.html` | us | `$0.99`，USD |
| `juno_tr.html` | tr | `₺49,99`，逗号小数 |
| `juno_jp.html` | jp | `¥150`，无小数 |
| `juno_tw.html` | tw | `$90.00` 其实是 TWD：`$` 不等于美元 |
| `juno_tw_l_en.html` | tw，`l=en` | `NT$90.00`：符号随页面语言变化 |
| `juno_ua.html` | ua | `0,99 USD`：地区与货币不是一一对应 |
| `juno_kr.html` | kr | 全角韩元符号 `￦`（U+FFE6），不是 `₩` |
| `juno_id.html` | id | `Rp 59ribu`，ibu 是“千”的紧凑写法 |
| `juno_de.html` | de | `0,99 €`，标题 In-App-Käufe |
| `juno_br.html` | br | `R$ 19,90`，葡萄牙语标题 |
| `juno_pk.html` | pk | `Rs 1,300.00` |
| `juno_ru.html` | ru | `99,00 ₽`，俄语标题 |
| `juno_vn.html` | vn | `29.000đ`，句点千位 |
| `juno_in.html` | in | `₹ 99` |
| `juno_th.html` | th | `฿29.00` |
| `juno_au.html` | au | `$1.99` 其实是 AUD，与美区的 `$0.99` 同名不同币 |
| `juno_gb.html` | gb | `£0.99` |
| `juno_hk.html` | hk | `HK$ 8.00`（中间是不换行空格），带前缀的美元符号 |
| `juno_my.html` | my | `RM4.90` |
| `juno_ph.html` | ph | `₱ 49.00`（中间是不换行空格） |
| `wechat_cn.html` | cn，微信 `id414478124` | `¥1.00`，与日元的 `¥150` 小数位不同 |

加上下面的 `juno_404_shell.html`，Juno 的样例覆盖地区清单上全部 20 个地区。

### 商品匹配

| 文件 | 地区 | 要点 |
| --- | --- | --- |
| `pokemon_us.html` | us，Pokémon GO `id1094591345` | 同名不同价：两条 Event Ticket |
| `pokemon_jp.html` | jp | 名称已本地化（“100 ポケコイン”）；有的名称尾部带空格 |
| `pokemon_jp_l_en.html` | jp，`l=en` | 名称统一为英文，价格格式不变 |
| `wechat_cn.html` | cn，微信 | 同一列表里中英文名称混排（“微信豆7个”与“21 WeBeans”） |
| `bilibili_cn.html` | cn，哔哩哔哩 `id736536022` | 4 条完全相同的条目（连续包月大会员） |

### 无内购与不可用

| 文件 | 地区 | 要点 |
| --- | --- | --- |
| `wikipedia_us.html` | us，Wikipedia `id324715238` | `hasInAppPurchases` 为 false，没有内购小节 |
| `spotify_jp.html` | jp，Spotify `id324684580` | `hasInAppPurchases` 为 false，另有“外部決済”小节 |
| `juno_404_shell.html` | cn（该应用不可用） | HTTP 404 的通用空壳页，原样保留；“应用不存在”返回的是同一页面 |

## 合成样例

| 文件 | 说明 |
| --- | --- |
| `broken_structure.html` | 页面结构变化后的空壳页：既没有内嵌 JSON，也没有 Information 列表 |
| `embedded_only.html` | 只有内嵌 JSON、没有渲染后的 DOM |

## 重新生成

先用 `poc_probe.py fetch --out var/poc/raw <目标>` 取得原始页面，再裁剪。`--iap` 按结构定位内购区块，
不依赖随语言变化的标题：

```bash
uv run --project backend python -I backend/scripts/poc/extract_fixture.py \
    var/poc/raw 6475594930_us backend/tests/fixtures/poc/juno_us.html --iap
```

## 注意

- 样例里的名称与价格只是抓取当日的公开页面内容，不是稳定数据。测试断言应针对结构与格式。
- 页面结构随时可能变化。解析失败时返回解析失败或未展示状态，不得假装没有内购。
