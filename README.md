# crm_lead 线索表模型与迁移（S2-CRM-005）

会员空间平台 CRM 的第一张业务表：**线索（lead）**。本仓库交付 SQLAlchemy 2 模型、
Alembic 迁移、约束测试与本文档。目标库为 PostgreSQL 16。

```
crm/
  models/lead.py             crm_lead 模型、枚举、CHECK 谓词、查询辅助
  models/interaction.py      crm_interaction 的对接点（表名 / 外键名 / 注释）
  shared/base.py             公共列 mixin 与 Alembic 命名约定
  migrations/versions/0001_lead_table.py          建设 crm_lead + 全部约束与索引
  migrations/versions/0002_interaction_lead_fk.py 为 crm_interaction.lead_id 补外键
tests/
  test_lead_constraints.py   26 个约束用例（状态 / 初判分 / 负责人 / 来源 ...）
  test_migration_roundtrip.py 21 个往返、零漂移、外键、索引、扩展归属与占用检查用例
```

## 一、字段

除统一公共字段外，业务字段如下（长度与可空性与迁移脚本一致）：

| 字段 | 类型 | 空 | 说明 |
| --- | --- | --- | --- |
| `source` | varchar(20) | 否 | 来源，见 §二 |
| `source_detail` | varchar(200) | 是 | 来源说明：活动编号、推荐会员 id、渠道伙伴编号等 |
| `company_name` | varchar(200) | 否 | 企业名称原文，不做归一化，保留录入写法 |
| `contact_name` | varchar(50) | 是 | 联系人 |
| `mobile` | varchar(16) | 是 | 手机号，E.164（`+` + 7~15 位数字），CHECK 约束 |
| `demand_summary` | text | 是 | 需求描述 |
| `initial_score` | smallint | 是 | 初判分 0~100，NULL 表示尚未初判 |
| `owner_user_id` | uuid | 是 | 负责人；状态为已分派类时必填 |
| `status` | varchar(20) | 否 | 线索状态，见 §三，默认 `new` |
| `assigned_at` | timestamptz | 是 | 分配时间；状态 `assigned` 时必填 |
| `first_contacted_at` | timestamptz | 是 | 首次联系时间；状态 `contacting` 时必填 |
| `follow_up_due_at` | timestamptz | 是 | 跟进时限（SLA 时钟），用于逾期查询 |
| `disqualify_reason` | varchar(20) | 是 | 无效原因，见 §四，只能出现在无效/退回状态 |
| `company_id` | uuid | 是 | 匹配到的企业档案 id，转化后回填（企业表在别的工单） |
| `contact_id` | uuid | 是 | 匹配到的联系人 id（同上，先只建列） |
| `converted_opportunity_id` | uuid | 是 | 转化出的商机 id；外键由商机表迁移补建 |
| `merged_into_id` | uuid | 是 | 去重后被合并到的线索，自引用外键，`ON DELETE SET NULL` |

公共字段（`crm/shared/base.py`）：`id` uuid 主键（`gen_random_uuid()`）、`org_id`、
`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）。
金额、比例等一律整数，本表无数值金额字段。

## 二、来源 `source`

| 枚举 | 含义 |
| --- | --- |
| `website_form` | 官网表单 |
| `mini_program` | 小程序 |
| `event` | 活动报名 |
| `referral` | 会员推荐 |
| `walk_in` | 到访 |
| `partner` | 渠道伙伴 |
| `outbound` | 主动开发 |
| `other` | 其他 |

## 三、状态 `status` 与状态机

| 枚举 | 含义 | 负责人 | 附加要求 |
| --- | --- | --- | --- |
| `new` | 待分配（公海） | 可空 | 无 |
| `assigned` | 已分配 | **必填** | `assigned_at` 非空 |
| `contacting` | 跟进中 | **必填** | `first_contacted_at` 非空 |
| `qualified` | 有效 | **必填** | 无 |
| `converted` | 已转商机 | **必填** | `converted_opportunity_id` 回填（业务层保证） |
| `disqualified` | 无效 | 可空 | `disqualify_reason` 非空（业务层保证） |
| `recycled` | 退回公海 | 可空 | 可保留 `disqualify_reason` |

```
new --assign--> assigned --first_touch--> contacting --qualify--> qualified --convert--> converted
                                   \--disqualify--> disqualified --recycle--> recycled --reassign--> new
```

状态迁移由服务层负责；数据库只保证上表的**不变量**，任何绕过服务层的写入
（脚本、导入、修复 SQL）同样被约束拦住。

## 四、无效原因 `disqualify_reason`

`no_demand` 无需求、`unreachable` 联系不上、`duplicate` 重复、`competitor` 竞品、
`other` 其他。仅当状态为 `disqualified` / `recycled` 时可写。

## 五、数据库约束（10 个 CHECK + 1 个自引用外键）

| 约束 | 内容 |
| --- | --- |
| `ck_crm_lead_source_valid` | `source` ∈ 8 个来源 |
| `ck_crm_lead_status_valid` | `status` ∈ 7 个状态 |
| `ck_crm_lead_disqualify_reason_valid` | 原因 ∈ 5 个枚举或 NULL |
| `ck_crm_lead_disqualify_reason_status` | 原因是 NULL 或状态 ∈ {disqualified, recycled} |
| `ck_crm_lead_initial_score_range` | `initial_score IS NULL OR initial_score BETWEEN 0 AND 100` |
| `ck_crm_lead_owner_required` | 状态 ∈ {assigned, contacting, qualified, converted} 时 `owner_user_id` 非空 |
| `ck_crm_lead_assigned_at_required` | 状态 `assigned` 时 `assigned_at` 非空 |
| `ck_crm_lead_contacted_at_required` | 状态 `contacting` 时 `first_contacted_at` 非空 |
| `ck_crm_lead_merged_into_not_self` | `merged_into_id` 不能等于自身 `id` |
| `ck_crm_lead_mobile_e164` | `mobile` 为 NULL 或匹配 `^\+[1-9][0-9]{6,14}$` |
| `fk_crm_lead_merged_into_id_crm_lead` | 自引用外键，`ON DELETE SET NULL` |

负责人约束的谓词由 `owner_required_violations()` 生成，**同一个函数**既写进
CHECK，也用于 ORM 侧的 `Lead.owner_required_violations()` 守卫，两边不可能
出现「应用放行、数据库拒绝」或反之的分歧。

## 六、索引

| 索引 | 列 | 用途 |
| --- | --- | --- |
| `ix_crm_lead_org_status_due` | `(org_id, status, follow_up_due_at)`，部分索引 `WHERE deleted_at IS NULL` | 本租户「我的待跟进 / 逾期」列表 |
| `ix_crm_lead_org_owner_status` | `(org_id, owner_user_id, status)` | 销售员工作量与看板 |
| `ix_crm_lead_org_mobile` | `(org_id, mobile)`，部分索引 `WHERE mobile IS NOT NULL` | 同租户按手机号去重 |
| `ix_crm_lead_company_name_trgm` | `company_name` | 企业名模糊检索：`GIN (company_name gin_trgm_ops)`，由迁移安装的 `pg_trgm` 提供 |
| `ix_crm_lead_company_name_prefix` | `company_name`（`text_pattern_ops`） | 企业名等值与前缀检索，不依赖任何扩展 |

四元组索引都带 `org_id` 前导列，跨租户查询不会命中。

## 七、与 crm_interaction 的对接点

`crm_interaction` 属于**另一个工单**（互动记录），本仓库不建这张表，只负责它的
`lead_id` 外键：

* 迁移 0001：若 `crm_interaction` 已存在，直接补 `lead_id -> crm_lead(id) ON DELETE SET NULL`；
* 迁移 0002：若表在 0001 之后才建（更常见的顺序），再补一次；已存在则跳过，幂等；
* 两段 `downgrade()` 都会删除该外键并还原列注释。

因此无论 `crm_interaction` 先建还是后建，升级到 head 之后该外键都在；删除线索时
互动记录保留、`lead_id` 置空。

`crm_interaction` 不在本项目的 ORM 声明里，`crm/migrations/env.py` 用
`include_object` 把它排除在 autogenerate 比对之外，避免把别人的表当成漂移。

## 八、运行

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME'
python -m alembic upgrade head        # 建表、约束、索引，并补 crm_interaction 外键
python -m alembic downgrade -1        # 回退到 0001（删 crm_interaction 外键）
python -m alembic upgrade head        # 再升回 head
python -m alembic check               # 输出 No new upgrade operations detected.
```

连接串只从环境变量 `DATABASE_URL` 读取，仓库内任何文件都不含口令；
`.env.example` 只有注释与空值。若 `psycopg` 连接串里含特殊字符，按 URL 规则转义（`#` 写成 `%23`）。

`pg_trgm` 是**工单硬性前置**，不是可选增强：需求明文要求 `company_name` 建 GIN 三元组
索引，而三元组索引只有 `pg_trgm` 能提供。0001 会把它装进独立的 `trgm` schema（不放进
`public`，业务 SQL 的 `%` 运算符不会被偷偷改写），再建
`GIN (company_name trgm.gin_trgm_ops)`。扩展缺失时升级**直接失败退出**，绝不建一个同名
B-tree 顶替——那样 `LIKE '%关键字%'` 会静默退化成全表扫描，而索引名字看上去还是对的。
下面「准备好 pg_trgm（前置条件）」是可以照抄执行的**正向步骤**；第「反证」小节只是
说明这条硬性要求确实生效，不是推荐用法。

#### 准备好 pg_trgm（前置条件，照抄可执行）

**官方 `postgres:16` 镜像自带 contrib，不需要再装扩展包。** 先实测确认：

```bash
docker run -d --name pg16trgm -e POSTGRES_PASSWORD=postgres -p 5433:5432 postgres:16
docker exec pg16trgm psql -U postgres -tAc \
  "SELECT name, default_version FROM pg_available_extensions WHERE name = 'pg_trgm'"
# 期望输出：pg_trgm|1.6
```

自建实例上按发行版选一条（两条都在本机实测过）：

| 发行版 / 来源 | 实际可用的包 | 说明 |
| --- | --- | --- |
| 官方 `postgres:16` 镜像、Debian trixie + PGDG | **`postgresql-16`** | 扩展文件就在服务器包里：`dpkg -S /usr/share/postgresql/16/extension/pg_trgm.control` 返回 `postgresql-16: …`；`apt-cache show postgresql-16` 里有 `Provides: postgresql-contrib-16`。**没有** `postgresql-16-contrib` 这个包（`apt-cache policy postgresql-contrib-16` 的 Candidate 是 none）。装 `postgresql-16` 即可 |
| Ubuntu 24.04 (noble) | **`postgresql-contrib`** | 元包，`Depends: postgresql-contrib-16`，由 `postgresql-16` 满足（`Provides: postgresql-contrib-16`）。`apt-get install -y postgresql-contrib` |

装完后用同一条 `pg_available_extensions` 查询确认 `pg_trgm` 的 `default_version` 是 `1.6`，
再跑迁移。完整实测记录见 `docs/evidence/pg16-trgm-prerequisite.txt`。

**如果扩展已经装在别的 schema**：升级会报错并给出
`ALTER EXTENSION pg_trgm SET SCHEMA trgm;` 的修正方法，本迁移不静默搬动别人的扩展。

#### 反证：缺扩展时升级必须失败（证明不会静默降级）

这一段是**设计选择的反面证明**，不是推荐用法：把扩展文件从服务器上拿掉（或用一个不带
contrib 的精简构建），`alembic upgrade head` 必须退出码 1，且库里不留半成品。

```bash
# 在不带 contrib 的实例上
python -m alembic upgrade head      # EXIT=1，RuntimeError: pg_trgm extension is not available …
# 事后检查：三样东西都不存在
psql -c "SELECT to_regclass('public.crm_lead'), to_regnamespace('trgm'), to_regclass('public.alembic_version')"
#         lead_table | trgm_schema | version_table
#        ------------+-------------+---------------
#                   |             |
```

原文见 `docs/evidence/pg16-without-contrib-upgrade-blocked.txt`（EXIT=1 与三个空值都在里面）。

### 扩展归属：谁建谁清

`trgm` schema 与 `pg_trgm` 只在本迁移**确实创建了它们**时才属于本迁移。下面三点是它
为什么可以安全 `DROP` 的理由：

1. **归属判定**：升级时先查 `pg_extension`。没装 → 建 `trgm` schema、安装扩展，并把固定
   标记串写进 `COMMENT ON SCHEMA trgm`（模块级变量跨进程会丢，库里的注释不会，`downgrade`
   才能在另一个进程里认领归属）；已经装在 `trgm` → 直接用，**不认领**（不是本迁移装的）；
   装在别的 schema（例如 `public`）→ 升级**报错中止**并给出修正方法。降级时注释不等于本迁移
   的标记就直接返回，预装在他处的扩展绝不认领、绝不删。
2. **依赖顺序**：GIN 索引依赖 `trgm.gin_trgm_ops`，所以 `downgrade()` 的顺序是
   删外键 → 删索引 → 删表 → `release_pg_trgm()`。顺序反了 PostgreSQL 会因为 RESTRICT
   直接报错（它不允许在操作符类还有索引依赖时删扩展）。
3. **删前占用检查**：`release_pg_trgm()` 在 DROP 之前先查 `pg_depend`，把「扩展的成员对象」
   与被「别人建在扩展之上的对象」分开：前者随扩展一起消失，后者是本迁移不该动的。仍有外部
   依赖时抛 `RuntimeError` 中止，不盲目 DROP。实测：另一张表上建的
   `GIN (company_name trgm.gin_trgm_ops)` 会让 `alembic downgrade base` 退出码 1 并报
   `pg_trgm cannot be released because 1 object(s) outside this migration still depend on it:
   pg_class index other_leads.other_leads_company_trgm`，扩展与 schema 原样保留；把那个索引删掉
   之后同一条降级命令退出码 0。原文见 `docs/evidence/pg16-trgm-extension-in-use.txt`。

两条 DROP 都走默认 RESTRICT：schema 里还有别的对象时 PostgreSQL 同样报错停下，
不会替别人连带删除。

对应测试：`test_downgrade_base_removes_the_trgm_schema_it_created`（自建的降到底必须消失）、
`test_downgrade_keeps_an_extension_installed_elsewhere`（预装的不许删、升级先报错）、
`test_downgrade_refuses_to_drop_an_extension_that_is_still_in_use`（外部依赖时降级必须中止）
与 `test_occupancy_check_lists_only_foreign_users`（占用检查只报别人的对象）。

CI（`.github/workflows/ci.yml`）在 `postgres:16` 服务容器上跑同一套迁移与测试，走的是
真正的 GIN 分支。官方镜像自带 contrib，所以 CI **不按包名装扩展**（Ubuntu 源里没有
`postgresql-16-contrib`；在 Debian/PGDG 上这个包名同样不存在，装了只会报「找不到包」），
改为由 `scripts/ci_preflight.py` 校验 `pg_available_extensions` 里确有 `pg_trgm` 并建好
测试用的模板库；扩展不可用时该步骤直接失败，不会带着弱索引往下跑。

### 无 contrib 实例上的验证开关（仅供测试，默认关闭）

有些开发机或托管实例没有 e2e 扩展包，`pg_trgm` 不可安装。为了让**其余全部 DDL**
（字段、10 个 CHECK、自引用外键、另外三个组合索引、`crm_interaction` 外键）在那种
机器上仍能被真实地往返验证，测试套件在检测到服务器没有 `pg_trgm` 时会设环境变量
`CRM_LEAD_TEST_SKIP_TRGM_INDEX=1`，迁移随即跳过两条企业名索引的 DDL，其余一字不改。

* 开关**默认关闭**：未设置、空串、`0`、`true` 都不会触发；只有值恰为 `1` 才生效；
* 开关是进程级环境变量：`migrated` fixture 记下进入时的值、用例结束时按记录恢复（不是简单删除），
  另有显式的泄漏断言 `trigram_switch_cleared`——用例前后取值必须一致，任何用例把开关留在进程里
  都会直接失败，因此用例顺序不会让「未设开关时必须失败」那条用例受污染；
* CI 与部署都不设这个开关；只有测试用例会临时设置，并由 `test_only_the_literal_one_disables_the_trigram_index` 钉死「只有字面量 `1` 生效」；
* 开关只由测试套件在「服务器确实没有 `pg_trgm`」时自行打开；生产与 CI 从不设置，未设置时
  `require_pg_trgm()` 保持硬性要求：服务器缺扩展就在建表之前报错退出，库里不会留下半成品
  （无 `crm_lead`、无 `alembic_version` 行）；
* 开关打开时，`alembic check` 的比对会跳过这两个索引名（两边都跳过），二者缺失**不会**
  被当成漂移，其余 schema 的漂移照常能查出来；
* 开关打开时这两条企业名索引**根本不创建**（没有同名 B-tree、也没有替身操作符类顶替），
  测试在那种库里直接用 `pg_indexes` 断言它们不存在，所以开关不可能把「弱索引」伪装成通过。

### AC1 的两态证据（有无 contrib 各一）

交付证据来自两台不同的 PostgreSQL 16.16 实例，必须分开读：一台**带 contrib**
（`pg_available_extensions` 里有 `pg_trgm` 1.6），一台**不带 contrib**（扩展目录里没有
`pg_trgm` 文件）。各文件证明哪一条，按下表对号入座：

| 证明什么 | 证据文件 | 结论 |
| --- | --- | --- |
| AC1：`upgrade head` → `downgrade -1` → `upgrade head` → `alembic check` 零漂移（带 contrib，真 GIN 在库） | `docs/evidence/pg16-with-contrib-roundtrip.txt` | 每一步 `EXIT=0`；`alembic check` 输出 `No new upgrade operations detected.`；`pg_indexes` 六行含 `USING gin (company_name trgm.gin_trgm_ops)` 与 `USING btree (company_name text_pattern_ops)`；`pg_constraint` 为 10 个 CHECK + 1 个外键 + 1 个主键 |
| AC1 的彻底回退：`downgrade base` 把表、索引、`trgm` schema 与扩展一起清掉，再 `upgrade head` 重建 | 同上 | `to_regclass('public.crm_lead')` 与 `to_regnamespace('trgm')` 都为空、`pg_extension` 里 `pg_trgm` 计数 0；再次 `upgrade head` 与 `check` 均 `EXIT=0` |
| AC2/AC3：`ck_crm_lead_owner_required` 与 `ck_crm_lead_initial_score_range` 真的在拦 | `docs/evidence/pg16-with-contrib-check-injection.txt` | 5 条违规语句全部 `SQLSTATE=23514` 且 `constraint=` 是对应约束名，3 条合法入库，表内 3 行 |
| 前置条件可执行：`pg_trgm` 从哪来 | `docs/evidence/pg16-trgm-prerequisite.txt` | 官方 `postgres:16` 镜像 `pg_available_extensions` 返回 `pg_trgm|1.6`；`dpkg -S` 指向 `postgresql-16`；`postgresql-contrib-16` 在该仓库无 Candidate；Ubuntu noble 的元包是 `postgresql-contrib` |
| 缺扩展时必须失败（反证，不是推荐用法） | `docs/evidence/pg16-without-contrib-upgrade-blocked.txt` | `alembic upgrade head` `EXIT=1`、`RuntimeError: pg_trgm extension is not available …`；事后 `crm_lead`、`trgm` schema、`alembic_version` 全空 |
| 扩展仍被外部占用时降级必须中止 | `docs/evidence/pg16-trgm-extension-in-use.txt` | `alembic downgrade base` `EXIT=1`、`RuntimeError: pg_trgm cannot be released because 1 object(s) …`；扩展与 schema 原样保留；删掉外部索引后同一命令 `EXIT=0` |
| AC1（不带 contrib 的一态）：其余全部 DDL 仍能往返 | `docs/evidence/pg16-without-contrib-pytest.txt`、`docs/evidence/junit-without-contrib-final.xml` | `42 passed, 5 skipped`，`EXIT=0`；两条企业名索引由测试专用开关钉掉，其余 DDL 一字不改 |
| AC2/AC3/AC4 与扩展归属的全套用例（带 contrib） | `docs/evidence/pg16-with-contrib-pytest.txt`、`docs/evidence/junit-contrib-final.xml` | `47 passed`，`EXIT=0`；junit `tests=47 failures=0 errors=0 skipped=0` |

换句话说：带 contrib 的实例证明「升级真的建出 GIN 三元组索引与前缀索引，降级把它们连同
扩展一起收干净，约束逐条在拦」；不带 contrib 的实例证明「缺扩展时升级报错、不留半成品」
以及「其余全部 DDL 往返零漂移」。两条路径都在 PostgreSQL 16.16 上实跑过。
## 九、测试

```bash
export TEST_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@HOST:PORT/TEMPLATE_DB'
python -m pytest tests
```

* 每一个用例自动新建一个临时库（`crm2772_t_<随机串>`），执行真实迁移，结束后
  `DROP DATABASE ... WITH (FORCE)`，用例之间互不干扰；
* 没有设置 `TEST_DATABASE_URL` 时用例会被跳过并给出提示，不会静默用 SQLite 冒充；
* 断言直接读 `pg_constraint`：校验 SQLSTATE 为 `23514` 且 `diag.constraint_name`
  是对应约束名，因此「被拒绝」必须是**这条约束**拒绝的。

PostgreSQL 16 实跑结果见交付正文：约束用例 26 例、迁移用例 21 例，共 47 例全部通过（带 contrib，真 GIN 索引在库）。
原始输出在 `docs/evidence/pg16-with-contrib-pytest.txt`（`47 passed`，`EXIT=0`），
同一轮次的 junit 报告是 `docs/evidence/junit-contrib-final.xml`（`tests=47 failures=0 errors=0 skipped=0`）。
服务器带 contrib 时，`test_trigram_indexes_are_real_not_a_weaker_stand_in` 与
`test_composite_and_text_indexes_exist` 断言 GIN 三元组索引与 `text_pattern_ops` 索引
真实存在（前者在服务器不带 contrib 时自动跳过）；不带 contrib 时
`test_trigram_index_switch_is_checked` 断言它们被开关显式跳过、且没有被同名 B-tree 冒充。
不带 contrib 那一态的原始输出在 `docs/evidence/pg16-without-contrib-pytest.txt`
（`42 passed, 5 skipped`，`EXIT=0`，junit `docs/evidence/junit-without-contrib-final.xml` 记 `tests=47 skipped=5`）；
跳过的是五条只在扩展存在时才有意义的用例：真 GIN 索引、自建 schema 与扩展被删、预装扩展不被删、外部占用时降级中止、占用检查只报外部对象。

### 反向验证（CHECK 真的在拦）

测试之外，还在迁移后的库上直接注入违规行，确认被数据库拒绝（见交付正文与 REVIEW）：

```sql
INSERT INTO crm_lead (org_id, source, company_name, status) VALUES (gen_random_uuid(), 'event', '虚构测试公司', 'assigned');
-- ERROR: violates check constraint "ck_crm_lead_owner_required"
INSERT INTO crm_lead (org_id, source, company_name, initial_score) VALUES (gen_random_uuid(), 'event', '虚构测试公司', -1);
-- ERROR: violates check constraint "ck_crm_lead_initial_score_range"
INSERT INTO crm_lead (org_id, source, company_name, initial_score) VALUES (gen_random_uuid(), 'event', '虚构测试公司', 101);
-- ERROR: violates check constraint "ck_crm_lead_initial_score_range"
```

## 十、已知边界

1. `owner_user_id`、`company_id`、`contact_id`、`converted_opportunity_id` 目前只有
   列没有外键，等相应用户 / 企业 / 联系人 / 商机表的工单落地后再补（届时用单独迁移，不动本迁移）。
2. 状态机迁移规则（谁能跳到谁）在服务层实现，本仓库只固化状态枚举与不变量。
3. 本仓库不包含 FastAPI 路由，线索接口由业务工单实现，直接复用 `crm.models.lead`。
