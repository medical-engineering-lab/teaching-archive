# backend/fonts —— 宋体 / 楷体 / Times New Roman（学校授权，**不入 Git**）

Phase 174 起，档案填写页与实时 PDF 统一使用宋体；Phase 185 起**补上楷体与
Times New Roman**，因为源表（85 表原件）的标题是 `楷体_GB2312`、拉丁默认字体是
`Times New Roman`。后端镜像在 `worker` 阶段把这里的字体装进
`/usr/share/fonts/truetype/tams/`，再用 fontconfig 别名把源表里写的族名对到实际文件。

## 需要的文件

| 文件 | 内容 | 族名（fontconfig 认的） | 大约体积 | 必需 |
| --- | --- | --- | --- | --- |
| `simsun.ttc` | 常规宋体（含 `NSimSun`） | `SimSun` / `宋体` / `NSimSun` | 18 MB | ✅ |
| `simsunb.ttf` | 宋体扩展（`SimSun-ExtB`，生僻字） | `SimSun-ExtB` | 22 MB | ✅ |
| `simkai.ttf` | 楷体（源表标题） | `KaiTi` / `楷体` / `KaiTi_GB2312` | 6 MB | ✅（Phase 185） |
| `times.ttf` / `timesbd.ttf` 等 | Times New Roman（源表拉丁默认） | `Times New Roman` | 各 ~0.5 MB | 可选 |

> ⚠️ **`simkai.ttf` 的内部族名是 `KaiTi` / `楷体`，不是 `楷体_GB2312`。**
> 源 DOCX 里写的是 `楷体_GB2312`，直接 `fc-match 楷体_GB2312` 会落到 DejaVu Sans。
> 所以 `backend/deploy/fonts/69-kaiti-alias.conf` 做了 pattern 级强绑定，把
> `楷体_GB2312` / `KaiTi_GB2312` / `楷体` 一起对到 `KaiTi`。**不要只放字体文件、
> 忘了这个 conf**，否则 PDF 里标题会静默变成黑体/DejaVu。

放好之后目录应当是：

```text
backend/fonts/
├── README.md        ← 本文件（入库）
├── simsun.ttc       ← 不入库
├── simsunb.ttf      ← 不入库
├── simkai.ttf       ← 不入库（Phase 185）
└── times*.ttf       ← 不入库（可选）
```

## 为什么不在仓库里

1. **授权**：宋体 / 楷体是商业字体，只有学校（或其授权范围）内的构建才应携带；
   Git 历史里留一份副本等于把授权文件散播到每个克隆。
2. **体积**：合计近 50 MB，随每次克隆下载没有意义。

因此 `.gitignore` 忽略了 `backend/fonts/*.ttc|*.ttf`，**部署机/构建机需要单独放置**。

## 从哪里取

- Windows：`C:\Windows\Fonts\simsun.ttc`、`C:\Windows\Fonts\simsunb.ttf`、
  `C:\Windows\Fonts\simkai.ttf`、`C:\Windows\Fonts\times.ttf`
  （本机实施时即从这里复制；是否可随镜像分发请按学校授权确认）；
- 或由学校信息中心提供的授权字体包。

## 构建期校验

`backend/Dockerfile` 的 `worker` 阶段会执行（任一条不满足即 **构建失败**）：

```bash
fc-match -f '%{file}\n' SimSun        # 期望 */simsun.ttc
fc-match -f '%{file}\n' 宋体           # 期望 */simsun.ttc
fc-match -f '%{file}\n' NSimSun      # 期望 */simsun.ttc

fc-match -f '%{file}\n' 楷体_GB2312    # 期望 */simkai.ttf
fc-match -f '%{file}\n' KaiTi_GB2312 # 期望 */simkai.ttf
fc-match -f '%{file}\n' KaiTi        # 期望 */simkai.ttf
fc-match -f '%{file}\n' 楷体           # 期望 */simkai.ttf
```

`Times New Roman` 缺字体时只 **WARN 不失败**：容器里会由 Liberation Serif 度量顶替，
表头/表号里的拉丁字形与原件略有差异，但不会破版。要完全一致就把 `times*.ttf` 放进来。

这是刻意的：宁可构建不过，也不要让 Noto Sans CJK / DejaVu 顶上去、产出一份
「看着像宋体/楷体但 `pdffonts` 不是」的 PDF。

## 容器内自查（部署后）

```bash
docker compose exec backend fc-match SimSun         # 期望 .../simsun.ttc
docker compose exec backend fc-match 宋体            # 期望 .../simsun.ttc
docker compose exec backend fc-match 楷体_GB2312     # 期望 .../simkai.ttf
docker compose exec backend fc-match 'Times New Roman'
docker compose exec backend fc-list | grep -iE 'simsun|kai'
```

PDF 侧（标题应为楷体，正文应为宋体）：

```bash
docker compose exec backend pdffonts /tmp/预览.pdf
```

若 `pdffonts` 里出现 `NotoSansCJK` / `DejaVu`，按顺序排查：

1. 上面几条 `fc-match` 是否指到了 `backend/fonts/` 里的文件（别名 conf 是否 COPY 进镜像）；
2. DOCX 里是否残留别的字体（`python scripts/normalize_form_templates.py`）；
3. 该 run 是否落在 `TamsSourceTitle` 区域之外（分区策略见
   `app/services/docx_font.py` 的模块注释）。
