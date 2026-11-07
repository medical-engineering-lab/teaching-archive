# DR-003 · `replace_required_forms` 的两个契约未定义点（待裁决）

- **结论**：`replace_required_forms`（`task_service.py:1702-1791`）在补测时暴露两处
  「实现有一个行为、但**拿不出业务依据**说它就该这样」的点。按 README §2.5 四问，
  两者都判为 **【未定义】** —— **停下、开本 DR 等裁决，不自行选**。
  测试**不写死**当前实现行为，改为 `xfail` 挂本 DR 的锚点；裁决落地后再让测试跟上。

- **适用范围**：
  - **适用**：仅 `replace_required_forms` 的**输入校验 / 冲突文案**这两点。
  - **不适用**：`replace_required_forms` 其余已钉住的契约（表单不存在/停用 → 400、
    已有实例的项不可删 → 409 整批中止、按 `(sort, form_id)` 稳定排序、审计 `required_forms_update`）
    —— 那些有依据（见 `docs/phase23-stage6-task-center.md` §13.3 / `docs/当前口径.md`），**不**在本 DR 范围。

- **两个未定义点**：

  | # | 现象（实测） | 拿不出锚点的原因 | 待裁决的问题 |
  |---|---|---|---|
  | 1 | `form_ids` 用 `dict.fromkeys` 去重（`:1718`），但 `session.add` 按 `items` 逐条落（`:1771-1780`）——**重复提交同一表单会加多行** | 没有文档 / DR 说「重复 form_id 该报 400」或「该去重加一行」；`list_checklist_presets` 的去重是**另一入口**（历史绑表清单指纹聚合），不能套用 | 重复 form_id 应该**拒绝（400）**、**去重**、还是**维持加多行**？ |
  | 2 | 被移除项已有实例时，文案回退 `str(form_id)`（`:1758-1759`），**不带表号表名**——因为 `forms` 只查了「要保留的 form_ids」，被移除项查不到 | `phase23-stage6-task-center.md:280` 只说「409 **点名**」，**没明说点名文案必须带表号表名**；而实现要带表号表名就得**额外查被移除项的表单**（一处改实现） | 409 文案应该**带表号表名**（需改实现补查）、还是**回退 form_id 可接受**？ |

- **依据**（为什么判「未定义」而不是「实现错」或「测试错」）：
  1. `docs/phase23-stage6-task-center.md:280` ——「绑表 5 · 删已提交清单项 → 被拒 ✅ `replace_required_forms` 409 点名」。
     只给了「要 409 点名」，**没有**点名文案的字段口径 → 点 2 拿不出「必须带表号表名」的锚点。
  2. 全仓 `docs/` **无**任何「重复 form_id」的约束记录（`grep 重复 form_id / 去重` 无命中 `replace_required_forms` 的入参契约）。
     → 点 1 拿不出「该报错 / 该去重」的锚点。
  3. README §2.5 第 1 条硬约束：**拿不出锚点 → 一律算「未定义」**，不算「实现错」。
     （判「实现错」必须能指出「哪条规则说实现该是别样」—— 这两点都指不出来。）

- **推翻**：无（这两点**从未被裁决过**，不是推翻旧口径，而是「从未定义」）。
  但**就地标注**前一批补测的两处「向实现低头」的写法（作为「未定义被当成契约写死」的现场证据）：
  1. `backend/tests/test_phase118b_replace_required_forms.py::test_duplicate_form_ids_deduplicated_before_lookup`
     （已被裁决补记① 取代：更名为守卫 test_replace_required_forms_rejects_duplicate_form_ids）
     原断言 `[a.form_id for a in sess.added] == [1, 1]`（把「加多行」当成契约）。
  2. 同文件 `::test_removing_form_with_instance_409`（裁决后仍有效，见补记②）/
     `::test_removed_form_label_falls_back_to_id`（已被裁决补记② 取代：该用例随「不写死现状」回退删除）
     原断言 `exc.value.message.endswith("：3")`（把「回退 form_id」当成契约）。
  3. `docs/phase118b-task-service-coverage.md` §3.5 契约第 1、4 条 —— 原文同款「写死实现行为」。

- **理由**：补测试的价值是「钉住**契约**」，不是「钉住**现状**」。这两点现状**没有契约背书**，
  若把「实现今天怎么做」写进断言，就等于替作者**默认**了一个从未被裁决过的行为 ——
  将来有人按「业务直觉」改掉它，测试会莫名红，却查不到「为什么不能改」。
  （交办 §2 原话：「要防的反作用是因找不出 bug 就把断言写松 —— **断言该红就红**。」）

- **副作用清单**：

  | 用户动作 | 系统实际改动 |
  |---|---|
  | 提交 `items` 里含重复 `form_id` | **现状**：加多行（每行一份）；**待裁决**（可能改 400 / 去重） |
  | 整体替换清单，删掉一个有实例的旧项 | **现状**：409，文案只列 `form_id`（不带表号表名）；**待裁决**（可能改带表号表名） |

- **守卫测试**：`backend/tests/test_phase118b_replace_required_forms.py::test_duplicate_form_ids_deduplicated_before_lookup`
  （已被裁决补记① 取代：更名为 test_replace_required_forms_rejects_duplicate_form_ids；
  原 `xfail`，`strict=False`，挂本 DR）
  与 `::test_removing_form_with_instance_409`（裁决后有效，见补记②）/
  `::test_removed_form_label_falls_back_to_id`（已被裁决补记② 取代：该用例随「不写死现状」回退删除）。
  裁决落地后，去掉 `xfail`、按最终契约写死断言 —— **已于 2026-10-14 完成（见补记①②）**。

- **不变式**：`replace_required_forms` 的入参契约与冲突文案**必须有一个可指认的依据** ——
  没有依据的点，宁可标「未定义」挂 DR，也不许把「实现现状」冒充「契约」写进测试。

---

## 裁决补记①（2026-10-14）：点1 重复 `form_id` → **400 拒绝**

- **裁决**：`items` 里同一 `form_id` 出现两次 → **400**，文案
  `同一张表只能出现一次，份数请用 copies 表达`。
- **依据**：`TaskRequiredForm.copies` 字段的存在 —— 份数**本来就有**表达方式（`copies`），
  重复行没有。
- **理由**：重复行是**协议误用**；隐式合并会**掩盖客户端 bug**；系统不隐式解释含糊输入。
- **实现**：`task_service.replace_required_forms` 在**查表之前**校验唯一性
  （`dict.fromkeys` 去重后长度 != `len(items)` → 400）。原 `dict.fromkeys` 的去重语义
  由此从「实现细节」升格为「入参契约」。
- **删除的自造依据**：原测试
  `test_duplicate_form_ids_deduplicated_before_lookup` docstring 里那句
  「属调用方契约，实现不吞」—— **文档 / DR 里没有这句话**，属「拿当前代码当依据」，
  按四问纪律应判「未定义」（本 DR 点1 就是这么来的）。该测试已被守卫测试取代。
- **守卫测试**：
  `backend/tests/test_phase118b_replace_required_forms.py::test_replace_required_forms_rejects_duplicate_form_ids`
  （校验在查表之前 → 队列为空，`assert_consumed` 反向钉住「不查表就拒绝」）。

---

## 裁决补记②（2026-10-14）：点2 409 文案 → **必须带「表号 表名」，改实现**

- **裁决**：被移除项已有实例的 409 文案**必须带「表号 表名」**（如 `JG-03 教学进度表`），
  不接受裸 `form_id` 回退。
- **依据**：原实现是**死分支** —— `forms` 只查「要保留的 form_ids」，被移除项的
  `forms.get(old.form_id)` 恒为 `None`，漂亮分支（带表号表名）**永远走不到**，用户看到的是
  `…不可删除（需先撤回对应提交）：3` 这样的裸 id。**死分支证明作者本意就是显示名字**；
  拒绝类文案要给用户可判断的信息，裸 id 无意义。
- **改法（最小，单独 commit，不混进补测试）**：查表集合从 `form_ids` 扩为
  `form_ids ∪ {old.form_id for old in existing}`（把「旧清单查」提到「表单查」之前）；
  ⚠️ 「表单不存在 / 已停用 → 400」的校验循环**仍只走 `form_ids`**，不跟着扩大
  （被移除项已停用不影响 409 点名；此时该表查不到 → 文案回退裸 id，属可接受的边角）。
- **守卫测试**：
  `backend/tests/test_phase118b_replace_required_forms.py::test_removing_form_with_instance_409`
  （去 `xfail`，断言文案含 `JG-03 教学进度表`）。
- **流程备注**：本点是「契约裁决为『实现不对』→ 改实现是正确动作」的实例 ——
  按 §0-③ 流程澄清：**单独立项、单独 commit**，不混进补测试的 commit。
