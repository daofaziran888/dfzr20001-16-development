<template>
  <section class="page loading-page">
    <header class="page-head">
      <div>
        <h2>装车核销</h2>
        <p class="page-desc">
          按确认包装箱导出装车页，发运工作台关联实际装车页，扫码提交后生成装车核销记录。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" :disabled="busy" @click="reloadAll">刷新</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-banner" data-testid="loading-error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-banner" data-testid="loading-notice">{{ notice }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">可装车箱</span>
        <strong class="stat-value">{{ readyBoxCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">当前页行数</span>
        <strong class="stat-value">{{ sheet?.rows.length ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已核销箱</span>
        <strong class="stat-value">{{ workbench?.writeoffs.length ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">有效过磅交接</span>
        <strong class="stat-value">{{ workbench?.valid_handover ? `#${workbench.valid_handover.id}` : '—' }}</strong>
      </article>
    </div>

    <!-- 1. 包装批与箱登记 -->
    <section class="panel">
      <h3>1. 确认包装批与独立箱</h3>
      <div class="inline-form">
        <label>
          <span>已确认包装批</span>
          <select v-model.number="packingId" data-testid="packing-select" @change="loadBoxes">
            <option :value="0" disabled>请选择包装批</option>
            <option v-for="item in packings" :key="item.packing_id" :value="item.packing_id">
              {{ item.登记编号 }} · {{ item.包装形式 }} · {{ item.净含量 }}（{{ item.ready_count }}/{{ item.box_count }} 箱可装车）
            </option>
          </select>
        </label>
        <label>
          <span>箱号</span>
          <input v-model.trim="newBoxNo" data-testid="box-no" placeholder="如 JIA-001" />
        </label>
        <label>
          <span>净重(kg)</span>
          <input v-model.number="newBoxWeight" type="number" min="0" step="0.1" />
        </label>
        <button class="btn primary" type="button" data-testid="register-box"
          :disabled="busy || !packingId || !newBoxNo" @click="onRegisterBox">
          登记确认箱
        </button>
      </div>
      <table class="data-table compact">
        <thead>
          <tr><th>箱号</th><th>包装批</th><th>批次号</th><th>状态</th><th>所在页</th><th>补印来源</th></tr>
        </thead>
        <tbody>
          <tr v-for="box in boxes" :key="box.id" :data-testid="`box-${box.box_no}`">
            <td><strong>{{ box.box_no }}</strong></td>
            <td>{{ box.packing_id }}</td>
            <td>{{ box.batch_no || '—' }}</td>
            <td><span class="tag" :class="boxTagClass(box.status)">{{ box.status }}</span></td>
            <td>{{ box.page_no || '—' }}</td>
            <td>{{ box.reprint_of ? '补印箱' : '—' }}</td>
          </tr>
          <tr v-if="!boxes.length">
            <td colspan="6" class="empty-state">该包装批暂无已登记箱</td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 2. 生成/下载装车页 -->
    <section class="panel">
      <h3>2. 按确认箱生成装车页</h3>
      <div class="inline-form">
        <label>
          <span>发运单</span>
          <select v-model.number="shipmentId" data-testid="shipment-select">
            <option :value="0" disabled>请选择发运单</option>
            <option v-for="shipment in shipments" :key="shipment.id" :value="shipment.id">
              #{{ shipment.id }} {{ shipment['收货方'] }} / {{ shipment['物流单号'] }}
            </option>
          </select>
        </label>
        <label>
          <span>装车页页号（可留空自动生成）</span>
          <input v-model.trim="pageNoInput" data-testid="page-no-input" placeholder="如 LOAD-001-0001" />
        </label>
        <label>
          <span>本车过磅交接页号</span>
          <input v-model.trim="handoverPageNo" data-testid="handover-page-no" placeholder="如 WB-0001" />
        </label>
        <button class="btn primary" type="button" data-testid="create-sheet"
          :disabled="busy || !packingId" @click="onCreateSheet">
          生成装车页
        </button>
        <button class="btn" type="button" data-testid="download-sheet"
          :disabled="busy || !sheet" @click="onDownloadSheet">
          重新下载核销页
        </button>
        <button class="btn" type="button" data-testid="attach-sheet"
          :disabled="busy || !sheet || !shipmentId" @click="onAttachSheet">
          关联到发运单
        </button>
      </div>

      <div v-if="sheet" class="sheet-head">
        <div>
          <strong>页号 {{ sheet.page_no }}</strong>
          <span class="tag">{{ sheet.status }}</span>
          <span class="muted">版本 v{{ sheet.version }} / 最新 v{{ sheet.current_version }}</span>
          <span class="muted">过磅交接页号：{{ sheet.handover_page_no }}</span>
          <span class="muted">发运单：{{ sheet.shipment_id ?? '未关联' }}</span>
        </div>
        <div class="page-actions">
          <a class="btn" :href="exportUrl" target="_blank" rel="noopener">导出本页 CSV</a>
        </div>
      </div>

      <table v-if="sheet" class="data-table compact">
        <thead>
          <tr>
            <th>行号</th><th>箱号</th><th>扫码状态</th><th>核销状态</th>
            <th>当前箱状态</th><th>页号</th><th>过磅交接页号</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in sheet.rows" :key="row.row_no" :data-testid="`sheet-row-${row.box_no}`">
            <td>{{ row.row_no }}</td>
            <td><strong>{{ row.box_no }}</strong></td>
            <td>
              <span class="tag" :class="row.scan_status === '已扫码' ? 'ok' : 'muted-tag'">
                {{ row.scan_status }}
              </span>
            </td>
            <td>
              <span class="tag" :class="row.writeoff_status === '已核销' ? 'ok' : 'muted-tag'">
                {{ row.writeoff_status }}
              </span>
            </td>
            <td>{{ row.当前箱状态 }}</td>
            <td>{{ sheet.page_no }}</td>
            <td>{{ sheet.handover_page_no }}</td>
            <td class="row-actions">
              <button class="link" type="button" :disabled="busy || !sheet.shipment_id"
                :data-testid="`scan-${row.box_no}`" @click="onScan(row.box_no)">
                扫码
              </button>
              <button class="link danger" type="button" :disabled="busy"
                :data-testid="`misprint-${row.box_no}`" @click="onMisprint(row.box_no)">
                补报错印
              </button>
            </td>
          </tr>
          <tr v-if="!sheet.rows.length">
            <td colspan="8" class="empty-state">本版本没有可装车行（已核销箱不重复占位）</td>
          </tr>
        </tbody>
      </table>

      <div v-if="sheet" class="page-actions submit-bar">
        <button class="btn primary" type="button" data-testid="submit-sheet"
          :disabled="busy || !sheet.shipment_id" @click="onSubmit">
          提交正式核销（仅已扫码箱）
        </button>
        <span class="muted">未扫码箱不会进入装车核销记录。</span>
      </div>

      <div v-if="pageStatus" class="page-status-box" data-testid="page-status">
        <div>
          <strong>旧页续办查询</strong>
          <span class="tag" :class="pageStatus.can_continue ? 'ok' : 'warn'">
            {{ pageStatus.can_continue ? '可继续办理' : '暂不可继续' }}
          </span>
        </div>
        <div class="muted">{{ pageStatus.说明 }}</div>
        <div>
          已核销箱号：{{ pageStatus.已核销箱号.join('、') || '无' }}
          ｜ 剩余箱号：{{ pageStatus.剩余箱号.join('、') || '无' }}
        </div>
        <div v-if="pageStatus.can_continue_at" class="muted">
          可继续办理时间：{{ pageStatus.can_continue_at }}
        </div>
        <div v-if="pageStatus.pending_reprint" class="muted">
          待补印错印箱：{{ pageStatus.pending_reprint.old_box_no }}
        </div>
      </div>

      <div v-if="lastSubmit" class="result-box" data-testid="submit-result">
        <strong>{{ lastSubmit.message }}</strong>
        <div>核销箱：{{ lastSubmit.writeoffs.map((w) => w.box_no).join('、') || '无' }}</div>
        <div v-if="lastSubmit.excluded.length" class="muted">
          未写入：
          <span v-for="item in lastSubmit.excluded" :key="item.box_no">
            {{ item.box_no }}（{{ item.reason }}）；
          </span>
        </div>
      </div>
    </section>

    <!-- 3. 补印 -->
    <section class="panel">
      <h3>3. 错印与补印记录</h3>
      <p class="muted">
        已核销箱保留旧版本箱号和打印依据；未核销错印箱单独留补印记录，补印后新箱号重新下载加入同车。
      </p>
      <table class="data-table compact">
        <thead>
          <tr><th>#</th><th>页号</th><th>旧箱号</th><th>新箱号</th><th>原因</th><th>状态</th><th>打印依据版本</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="reprint in reprints" :key="reprint.id" :data-testid="`reprint-${reprint.id}`">
            <td>{{ reprint.id }}</td>
            <td>{{ reprint.page_no }}</td>
            <td><strong>{{ reprint.old_box_no }}</strong></td>
            <td>{{ reprint.new_box_no || '—' }}</td>
            <td>{{ reprint.reason }}</td>
            <td><span class="tag" :class="reprint.status === '已补印' ? 'ok' : 'warn'">{{ reprint.status }}</span></td>
            <td>v{{ reprint.打印依据?.版本 }}</td>
            <td>
              <template v-if="reprint.status === '待补印'">
                <input v-model.trim="reprintNewBoxNo[reprint.id]" placeholder="实际补印箱号" />
                <button class="link" type="button" :disabled="busy || !reprintNewBoxNo[reprint.id]"
                  :data-testid="`complete-reprint-${reprint.id}`" @click="onCompleteReprint(reprint.id)">
                  登记补印
                </button>
              </template>
              <span v-else class="muted">—</span>
            </td>
          </tr>
          <tr v-if="!reprints.length">
            <td colspan="8" class="empty-state">暂无补印记录</td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 4. 发运工作台 -->
    <section class="panel">
      <h3>4. 发运工作台</h3>
      <div class="inline-form">
        <label>
          <span>查看发运单</span>
          <input v-model.number="workbenchShipmentId" type="number" min="1" data-testid="workbench-shipment" />
        </label>
        <button class="btn" type="button" :disabled="busy || !workbenchShipmentId" @click="loadWorkbench">
          读取工作台
        </button>
        <button class="btn" type="button" :disabled="busy || !workbenchShipmentId" data-testid="verify-shipment"
          @click="onVerify">
          核对首次提交 / 交接箱组
        </button>
      </div>

      <div v-if="workbench" data-testid="workbench">
        <h4>实际装车页</h4>
        <table class="data-table compact">
          <thead><tr><th>页号</th><th>版本</th><th>状态</th><th>过磅交接页号</th><th>可继续</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="page in workbench.pages" :key="page.page_no">
              <td>{{ page.page_no }}</td>
              <td>v{{ page.current_version }}</td>
              <td><span class="tag">{{ page.status }}</span></td>
              <td>{{ page.handover_page_no }}</td>
              <td>{{ page.can_continue ? '是' : '否' }}</td>
              <td class="muted">{{ page.说明 }}</td>
            </tr>
          </tbody>
        </table>

        <h4>装车核销记录</h4>
        <table class="data-table compact">
          <thead><tr><th>#</th><th>页号</th><th>版本</th><th>箱号</th><th>打印依据</th><th>过磅交接</th></tr></thead>
          <tbody>
            <tr v-for="writeoff in workbench.writeoffs" :key="writeoff.id"
              :data-testid="`writeoff-${writeoff.box_no}`">
              <td>{{ writeoff.id }}</td>
              <td>{{ writeoff.page_no }}</td>
              <td>v{{ writeoff.sheet_version }}</td>
              <td><strong>{{ writeoff.box_no }}</strong></td>
              <td class="muted">v{{ writeoff.打印依据?.版本 }} {{ writeoff.打印依据?.打印时间 }}</td>
              <td>{{ writeoff.handover_id ? `#${writeoff.handover_id}` : '—' }}</td>
            </tr>
            <tr v-if="!workbench.writeoffs.length">
              <td colspan="6" class="empty-state">暂无装车核销记录</td>
            </tr>
          </tbody>
        </table>

        <h4>整车过磅交接</h4>
        <table class="data-table compact">
          <thead><tr><th>#</th><th>过磅页号</th><th>箱组</th><th>毛重/皮重/净重</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="handover in workbench.handovers" :key="handover.id">
              <td>{{ handover.id }}</td>
              <td>{{ handover.handover_page_no || '—' }}</td>
              <td>{{ handover.box_nos.join('、') }}</td>
              <td>{{ handover.gross_weight ?? '—' }} / {{ handover.tare_weight ?? '—' }} / {{ handover.net_weight ?? '—' }}</td>
              <td>
                <span class="tag" :class="handover.valid ? 'ok' : 'muted-tag'">
                  {{ handover.valid ? '有效' : '已作废' }}
                </span>
              </td>
            </tr>
            <tr v-if="!workbench.handovers.length">
              <td colspan="5" class="empty-state">尚无过磅交接</td>
            </tr>
          </tbody>
        </table>

        <div class="inline-form handover-form">
          <label>
            <span>装车页</span>
            <select v-model="handoverForm.sheet_page_no">
              <option v-for="page in workbench.sheets" :key="page.page_no" :value="page.page_no">
                {{ page.page_no }}（v{{ page.current_version }}）
              </option>
            </select>
          </label>
          <label>
            <span>过磅交接页号</span>
            <input v-model.trim="handoverForm.handover_page_no" placeholder="如 WB-0001" />
          </label>
          <label>
            <span>箱组（逗号分隔）</span>
            <input v-model.trim="handoverForm.box_nos" data-testid="handover-boxes" :placeholder="workbench.final_box_nos.join(',')" />
          </label>
          <label>
            <span>毛重(kg)</span>
            <input v-model.number="handoverForm.gross_weight" type="number" step="0.1" />
          </label>
          <label>
            <span>皮重(kg)</span>
            <input v-model.number="handoverForm.tare_weight" type="number" step="0.1" />
          </label>
          <button class="btn primary" type="button" data-testid="create-handover"
            :disabled="busy || !workbenchShipmentId" @click="onCreateHandover">
            办理过磅交接
          </button>
        </div>
      </div>

      <div v-if="verify" class="result-box" data-testid="verify-result">
        <div>首次提交：{{ verify.first_submission_ok ? '已办成' : '未办成' }}
          （箱：{{ verify.first_submission_box_nos.join('、') || '无' }}）</div>
        <div>最终核销箱组：{{ verify.final_box_nos.join('、') || '无' }}</div>
        <div>过磅交接箱组：{{ verify.handover_box_nos.join('、') || '无' }}</div>
        <div>
          箱组一致：<strong :class="verify.handover_matches_final ? 'pass' : 'fail'">
            {{ verify.handover_matches_final ? '是' : '否' }}
          </strong>
          （有效交接 {{ verify.handover_count }} 张）
        </div>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  attachSheet,
  completeReprint,
  createHandover,
  createSheet,
  downloadSheet,
  getSheet,
  getSheetStatus,
  getWorkbench,
  listBoxes,
  listConfirmablePackings,
  listReprints,
  listSheets,
  loadingSheetExportUrl,
  registerBox,
  reportMisprint,
  scanBox,
  submitSheet,
  verifyShipment,
} from '@/api/loading-client'
import type {
  ConfirmablePacking,
  LoadingBox,
  LoadingSheet,
  PageStatus,
  Reprint,
  VerifyResult,
  Workbench,
  Writeoff,
} from '@/api/loading-client'
import { listEntries } from '@/api/backend-service'

const busy = ref(false)
const errorMessage = ref('')
const notice = ref('')

const packings = ref<ConfirmablePacking[]>([])
const packingId = ref(0)
const boxes = ref<LoadingBox[]>([])
const newBoxNo = ref('')
const newBoxWeight = ref<number | null>(null)

const shipments = ref<Record<string, string | number>[]>([])
const shipmentId = ref(0)
const pageNoInput = ref('')
const handoverPageNo = ref('')
const sheet = ref<LoadingSheet | null>(null)
const pageStatus = ref<PageStatus | null>(null)
const lastSubmit = ref<{
  message: string
  writeoffs: Writeoff[]
  excluded: { box_no: string; reason: string }[]
} | null>(null)

const reprints = ref<Reprint[]>([])
const reprintNewBoxNo = reactive<Record<number, string>>({})

const workbenchShipmentId = ref(0)
const workbench = ref<Workbench | null>(null)
const verify = ref<VerifyResult | null>(null)
const handoverForm = reactive<{
  sheet_page_no: string
  handover_page_no: string
  box_nos: string
  gross_weight: number | null
  tare_weight: number | null
}>({ sheet_page_no: '', handover_page_no: '', box_nos: '', gross_weight: null, tare_weight: null })

const exportUrl = computed(() => (sheet.value ? loadingSheetExportUrl(sheet.value.page_no, sheet.value.version) : '#'))
const readyBoxCount = computed(() => boxes.value.filter((box) => box.status === '已确认待装车').length)

function fail(error: unknown) {
  errorMessage.value = error instanceof Error ? error.message : '操作失败'
}

function boxTagClass(status: string): string {
  if (status === '已核销' || status === '已确认待装车') return 'ok'
  if (status === '错印待补印') return 'warn'
  if (status === '已作废') return 'muted-tag'
  return ''
}

async function run(task: () => Promise<void>) {
  busy.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    await task()
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

async function loadBoxes() {
  if (!packingId.value) {
    boxes.value = []
    return
  }
  boxes.value = await listBoxes({ packing_id: String(packingId.value) })
}

async function onRegisterBox() {
  await run(async () => {
    const box = await registerBox({
      packing_id: packingId.value,
      box_no: newBoxNo.value,
      net_weight: newBoxWeight.value,
      operator: '仓管',
    })
    notice.value = `箱 ${box.box_no} 已登记，可加入装车页`
    newBoxNo.value = ''
    newBoxWeight.value = null
    await Promise.all([loadBoxes(), reloadPackings()])
  })
}

async function onCreateSheet() {
  await run(async () => {
    const created = await createSheet({
      packing_id: packingId.value,
      shipment_id: shipmentId.value || null,
      page_no: pageNoInput.value || null,
      handover_page_no: handoverPageNo.value || null,
      operator: '发运员',
    })
    sheet.value = created
    notice.value = `装车页 ${created.page_no} 已生成，v${created.version} 共 ${created.row_count} 行`
    await afterSheetChange()
  })
}

async function onDownloadSheet() {
  if (!sheet.value) return
  await run(async () => {
    const downloaded = await downloadSheet(sheet.value!.page_no, {
      shipment_id: shipmentId.value || sheet.value!.shipment_id || null,
      operator: '发运员',
    })
    sheet.value = downloaded
    notice.value = `已重新下载 v${downloaded.version}；已核销箱不再占位`
    await afterSheetChange()
  })
}

async function onAttachSheet() {
  if (!sheet.value) return
  await run(async () => {
    sheet.value = await attachSheet(sheet.value!.page_no, shipmentId.value)
    notice.value = `装车页已关联发运单 #${shipmentId.value}`
    await afterSheetChange()
  })
}

async function onScan(boxNo: string) {
  if (!sheet.value) return
  await run(async () => {
    const result = await scanBox(sheet.value!.page_no, {
      box_no: boxNo,
      shipment_id: sheet.value!.shipment_id,
      version: sheet.value!.version,
      operator: '现场扫码员',
    })
    notice.value = result.message
    await refreshSheet()
  })
}

async function onMisprint(boxNo: string) {
  if (!sheet.value) return
  await run(async () => {
    const result = await reportMisprint(sheet.value!.page_no, {
      box_no: boxNo,
      reason: '箱号错印，仓管补报',
      reported_by: '仓管',
    })
    notice.value = result.message
    await afterSheetChange()
  })
}

async function onCompleteReprint(reprintId: number) {
  await run(async () => {
    const newBoxNo = reprintNewBoxNo[reprintId]
    const result = await completeReprint(reprintId, newBoxNo, '打印员')
    notice.value = result.message
    reprintNewBoxNo[reprintId] = ''
    await afterSheetChange()
  })
}

async function onSubmit() {
  if (!sheet.value || !sheet.value.shipment_id) return
  await run(async () => {
    const result = await submitSheet(sheet.value!.page_no, {
      shipment_id: sheet.value!.shipment_id!,
      version: sheet.value!.version,
      operator: '发运员',
    })
    lastSubmit.value = {
      message: result.message,
      writeoffs: result.writeoffs,
      excluded: result.excluded,
    }
    notice.value = result.message
    await afterSheetChange()
  })
}

async function refreshSheet() {
  if (!sheet.value) return
  sheet.value = await getSheet(sheet.value.page_no, sheet.value.version)
  await loadPageContext()
}

async function afterSheetChange() {
  await refreshSheet()
  await Promise.all([loadBoxes(), reloadPackings()])
  if (workbenchShipmentId.value) await loadWorkbench()
}

async function loadPageContext() {
  if (!sheet.value) {
    pageStatus.value = null
    return
  }
  const [status, reprintRows] = await Promise.all([
    getSheetStatus(sheet.value.page_no),
    listReprints({ page_no: sheet.value.page_no }),
  ])
  pageStatus.value = status
  reprints.value = reprintRows
}

async function reloadPackings() {
  packings.value = await listConfirmablePackings()
}

async function loadShipments() {
  const payload = await listEntries('shipment', {}).catch(() => null)
  shipments.value = (payload?.items ?? []) as Record<string, string | number>[]
}

async function loadWorkbench() {
  await run(async () => {
    workbench.value = await getWorkbench(workbenchShipmentId.value)
    if (!handoverForm.box_nos) {
      handoverForm.box_nos = workbench.value.final_box_nos.join(',')
    }
    if (!handoverForm.sheet_page_no && workbench.value.sheets.length) {
      handoverForm.sheet_page_no = workbench.value.sheets[workbench.value.sheets.length - 1].page_no
    }
    if (!handoverForm.handover_page_no && workbench.value.pages.length) {
      handoverForm.handover_page_no = workbench.value.pages[0].handover_page_no
    }
  })
}

async function onVerify() {
  await run(async () => {
    verify.value = await verifyShipment(workbenchShipmentId.value)
  })
}

async function onCreateHandover() {
  await run(async () => {
    const boxNos = handoverForm.box_nos
      .split(/[,，、\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const result = await createHandover({
      shipment_id: workbenchShipmentId.value,
      page_no: handoverForm.sheet_page_no || null,
      box_nos: boxNos,
      gross_weight: handoverForm.gross_weight,
      tare_weight: handoverForm.tare_weight,
      handover_page_no: handoverForm.handover_page_no || null,
      operator: '发运员',
    })
    if (!result.ok) {
      errorMessage.value = result.message
    } else {
      notice.value = result.message
    }
    workbench.value = await getWorkbench(workbenchShipmentId.value)
    if (sheet.value && workbench.value.sheets.some((item) => item.page_no === sheet.value!.page_no)) {
      await loadPageContext()
    }
  })
}

async function reloadAll() {
  await run(async () => {
    await Promise.all([reloadPackings(), loadShipments()])
    if (packingId.value) await loadBoxes()
    if (sheet.value) await refreshSheet()
    if (workbenchShipmentId.value) await loadWorkbench()
  })
}

onMounted(async () => {
  await run(async () => {
    await Promise.all([reloadPackings(), loadShipments()])
    const sheets = await listSheets()
    if (sheets.length) {
      sheet.value = sheets[sheets.length - 1]
      packingId.value = sheet.value.packing_id
      shipmentId.value = sheet.value.shipment_id ?? 0
      workbenchShipmentId.value = sheet.value.shipment_id ?? 0
      await Promise.all([loadBoxes(), loadPageContext()])
      if (workbenchShipmentId.value) await loadWorkbench()
    }
  })
})
</script>

<style scoped>
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.panel h3 { margin: 0 0 10px; font-size: 15px; }
.panel h4 { margin: 16px 0 8px; font-size: 13px; color: #334155; }
.inline-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-bottom: 10px;
}
.inline-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.inline-form input, .inline-form select {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 13px;
}
.compact th, .compact td { padding: 6px 8px; font-size: 12px; }
.sheet-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 8px 0;
  font-size: 13px;
}
.sheet-head .muted { margin-left: 8px; }
.muted { color: var(--muted); font-size: 12px; }
.tag {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 999px;
  background: #eef2f7;
  font-size: 11px;
}
.tag.ok { background: #dcfce7; color: #166534; }
.tag.warn { background: #fef3c7; color: #92400e; }
.tag.muted-tag { background: #f1f5f9; color: #64748b; }
.submit-bar { margin-top: 10px; align-items: center; }
.result-box {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f3f8ff;
  border-left: 3px solid var(--brand);
  font-size: 13px;
  line-height: 1.7;
}
.page-status-box {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px dashed var(--border);
  border-radius: 6px;
  background: #fafbfc;
  font-size: 12px;
  line-height: 1.8;
}
.notice-banner {
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #047857;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
}
.error-banner {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #b42318;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
}
.link.danger { color: #b42318; }
.pass { color: #15803d; }
.fail { color: #b42318; }
</style>
