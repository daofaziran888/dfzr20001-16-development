"""装车页与发运核销业务测试。

覆盖现场真实顺序：甲已扫码未提交、乙未扫、仓管补报丙箱号错印；
先用原页提交甲的正式核销，再实际补印丙，重新下载核销页把丙加入同车，
最后核对首次提交结果与过磅交接箱组。
"""
from __future__ import annotations

import unittest

from app.store import store
from app.services import service_for
from app.services.loading import (
    BOX_READY,
    BOX_SCANNED,
    BOX_WRITTEN,
    SHEET_MISPRINT,
    SHEET_PARTIAL,
    loading_service,
)


class LoadingScenarioBase(unittest.TestCase):
    def setUp(self):
        loading_service.reset()

        # 准备一个已确认包装批，避免受种子数据状态影响
        packing = store.rows("packing")[0]
        packing["status"] = "已确认"
        packing["包装形式"] = "袋装"
        packing["净含量"] = "250g"
        self.packing_id = int(packing["id"])

        # 发运门禁需要检测报告、认证资质、溯源码段
        for row in store.rows("testing"):
            row["status"] = "已确认"
        for row in store.rows("certification"):
            row["status"] = "已确认"
            row["有效期至"] = "2027-12-31"
        for row in store.rows("trace_code"):
            row["status"] = "已确认"

        self.shipment_a, errors = service_for("shipment").create_entry({
            "收货方": "同车收货方",
            "物流单号": f"LOAD-SHIP-A-{self._testMethodName}",
            "发运日期": "2026-11-27",
            "承运单位": "装车测试物流",
        })
        self.assertIsNotNone(self.shipment_a, errors)
        self.shipment_b, errors = service_for("shipment").create_entry({
            "收货方": "另一收货方",
            "物流单号": f"LOAD-SHIP-B-{self._testMethodName}",
            "发运日期": "2026-11-27",
            "承运单位": "装车测试物流",
        })
        self.assertIsNotNone(self.shipment_b, errors)

    def register_three_boxes(self):
        for box_no in ("JIA-001", "YI-001", "BING-001"):
            loading_service.register_box(
                self.packing_id, box_no, batch_no="BATCH-LOAD-001", net_weight=25,
            )
        return "JIA-001", "YI-001", "BING-001"


class TestIndependentBoxesOnSheet(LoadingScenarioBase):
    def test_every_sheet_row_is_one_physical_box(self):
        self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"],
            handover_page_no="WB-0001",
        )
        self.assertEqual(sheet["page_no"], "LOAD-001-0001")
        self.assertEqual(sheet["row_count"], 3)
        self.assertEqual([row["box_no"] for row in sheet["rows"]],
                         ["JIA-001", "YI-001", "BING-001"])
        self.assertEqual({row["row_no"] for row in sheet["rows"]}, {1, 2, 3})
        self.assertEqual(sheet["handover_page_no"], "WB-0001")
        self.assertEqual(sheet["print_basis"]["过磅交接页号"], "WB-0001")

    def test_unconfirmed_packing_boxes_cannot_enter_sheet(self):
        packing = store.find("packing", self.packing_id)
        packing["status"] = "待确认"
        with self.assertRaises(ValueError):
            loading_service.register_box(self.packing_id, "BAD-001")
        with self.assertRaises(ValueError):
            loading_service.create_sheet(self.packing_id)

    def test_duplicate_box_number_rejected(self):
        self.register_three_boxes()
        with self.assertRaises(ValueError):
            loading_service.register_box(self.packing_id, "JIA-001")


class TestScanSubmitAndMisprint(LoadingScenarioBase):
    def test_scanned_only_boxes_become_writeoffs(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"],
            handover_page_no="WB-0001",
        )
        page_no = sheet["page_no"]

        scan_result = loading_service.scan_box(
            page_no, jia, shipment_id=self.shipment_a["id"])
        self.assertTrue(scan_result["ok"])
        self.assertEqual(loading_service.get_box(jia)["status"], BOX_SCANNED)

        # 未扫码的乙、丙不能进入核销记录
        submit = loading_service.submit_sheet(page_no, self.shipment_a["id"])
        self.assertTrue(submit["ok"])
        self.assertEqual([w["box_no"] for w in submit["writeoffs"]], [jia])
        reasons = {item["box_no"]: item["reason"] for item in submit["excluded"]}
        self.assertIn("未扫码", reasons[yi])
        self.assertIn("未扫码", reasons[bing])
        self.assertEqual(loading_service.list_writeoffs(shipment_id=self.shipment_a["id"])[0]["box_no"], jia)

    def test_scenario_reprint_and_handover(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"],
            handover_page_no="WB-0001",
        )
        page_no = sheet["page_no"]

        # 1) 甲现场已扫码未提交
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])
        self.assertEqual(loading_service.get_box(jia)["status"], BOX_SCANNED)

        # 2) 仓管补报丙箱号错印
        misprint = loading_service.report_misprint(
            page_no, bing, reason="箱号错印：尾号 1 打成 7", reported_by="仓管")
        self.assertTrue(misprint["ok"])
        reprint_id = misprint["reprint"]["id"]
        self.assertEqual(loading_service.get_box(bing)["status"], "错印待补印")
        self.assertEqual(loading_service.get_sheet(page_no)["status"], SHEET_MISPRINT)

        # 3) 用原页提交甲的正式核销（乙未扫、丙错印均不写入）
        first = loading_service.submit_sheet(page_no, self.shipment_a["id"])
        self.assertTrue(first["ok"])
        self.assertEqual([w["box_no"] for w in first["writeoffs"]], [jia])
        self.assertEqual(first["submission"]["sheet_version"], 1)
        self.assertEqual(first["submission"]["打印依据"]["版本"], 1)
        self.assertEqual(sorted(first["submission"]["box_nos"]), [jia])
        self.assertEqual(loading_service.get_box(yi)["status"], BOX_READY)
        self.assertEqual(loading_service.get_box(bing)["status"], "错印待补印")

        # 旧版本保留甲已经核销的箱号和打印依据
        old_version = loading_service.get_sheet(page_no, version=1)
        old_jia = next(row for row in old_version["rows"] if row["box_no"] == jia)
        self.assertEqual(old_jia["writeoff_status"], "已核销")
        self.assertEqual(old_version["print_basis"]["打印时间"],
                         first["submission"]["打印依据"]["打印时间"])
        self.assertEqual(old_version["print_basis"]["打印箱组"], [jia, yi, bing])

        # 4) 实际补印丙，错印箱留独立补印记录
        done = loading_service.complete_reprint(
            reprint_id, "BING-001R", operator="打印员")
        self.assertTrue(done["ok"])
        self.assertEqual(loading_service.get_box(bing)["status"], "已作废")
        self.assertEqual(loading_service.get_box("BING-001R")["status"], BOX_READY)
        reprint = loading_service.list_reprints(page_no=page_no)[0]
        self.assertEqual(reprint["old_box_no"], bing)
        self.assertEqual(reprint["new_box_no"], "BING-001R")
        self.assertEqual(reprint["status"], "已补印")
        self.assertEqual(reprint["打印依据"]["版本"], 1)

        # 5) 重新下载核销页：甲不再占位，乙和补印丙进入新版本
        downloaded = loading_service.download_sheet(
            page_no, shipment_id=self.shipment_a["id"])
        self.assertEqual(downloaded["version"], 2)
        self.assertEqual([row["box_no"] for row in downloaded["rows"]],
                         [yi, "BING-001R"])
        self.assertNotIn(jia, [row["box_no"] for row in downloaded["rows"]])

        # 重新下载旧箱不会再次占用：甲不能重复核销
        with self.assertRaises(ValueError):
            loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])

        # 6) 把丙加入同车；乙仍未扫码，不进入核销
        scanned = loading_service.scan_box(
            page_no, "BING-001R", shipment_id=self.shipment_a["id"])
        self.assertTrue(scanned["ok"])

        handover = loading_service.create_handover(
            self.shipment_a["id"],
            page_no=page_no,
            box_nos=[jia, "BING-001R"],
            gross_weight=520,
            tare_weight=20,
            handover_page_no="WB-0001",
        )
        self.assertTrue(handover["ok"], handover["message"])
        self.assertEqual(handover["handover"]["box_nos"], sorted([jia, "BING-001R"]))
        self.assertEqual(handover["handover"]["box_count"], 2)
        self.assertEqual(handover["handover"]["net_weight"], 500.0)

        # 7) 核对第一次是否办成、最终核销箱组与交接箱组
        verify = loading_service.verify_shipment(self.shipment_a["id"])
        self.assertTrue(verify["first_submission_ok"])
        self.assertEqual(verify["first_submission_box_nos"], [jia])
        self.assertEqual(verify["final_box_nos"], sorted([jia, "BING-001R"]))
        self.assertEqual(verify["handover_box_nos"], sorted([jia, "BING-001R"]))
        self.assertTrue(verify["handover_matches_final"])
        self.assertEqual(verify["handover_count"], 1)

        # 乙仍然可以查旧页什么时候继续办理
        page_status = loading_service.page_status(page_no)
        self.assertIn(yi, page_status["剩余箱号"])
        self.assertFalse(page_status["can_continue"])  # 本车已经有效交接放车
        self.assertTrue(page_status["can_continue_at"] is None)

        # 8) 现场只允许一次有效过磅交接
        again = loading_service.create_handover(
            self.shipment_a["id"], page_no=page_no,
            box_nos=[jia, "BING-001R"], handover_page_no="WB-0001",
        )
        self.assertFalse(again["ok"])
        self.assertIn("只允许一次有效交接", again["message"])

    def test_misprint_reported_after_first_submit(self):
        """先提交甲的正式核销，再补报并实际补印丙。"""
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"],
            handover_page_no="WB-0002",
        )
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])
        first = loading_service.submit_sheet(page_no, self.shipment_a["id"])
        self.assertEqual([w["box_no"] for w in first["writeoffs"]], [jia])

        report = loading_service.report_misprint(page_no, bing, reason="提交后才发现错印")
        self.assertTrue(report["ok"])
        done = loading_service.complete_reprint(report["reprint"]["id"], "BING-003R")
        self.assertTrue(done["ok"])
        downloaded = loading_service.download_sheet(page_no, shipment_id=self.shipment_a["id"])
        self.assertEqual([row["box_no"] for row in downloaded["rows"]], [yi, "BING-003R"])

        # 旧版本甲的核销箱号与打印依据保持原样
        old = loading_service.get_sheet(page_no, version=1)
        old_row = next(r for r in old["rows"] if r["box_no"] == jia)
        self.assertEqual(old_row["writeoff_status"], "已核销")
        self.assertEqual(old["print_basis"]["版本"], 1)

    def test_handover_page_no_single_use(self):
        """同一过磅交接页号只能用于一次有效交接。"""
        jia, yi, bing = self.register_three_boxes()
        sheet_a = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"],
            handover_page_no="WB-SAME",
        )
        loading_service.scan_box(sheet_a["page_no"], jia, shipment_id=self.shipment_a["id"])
        ok = loading_service.create_handover(
            self.shipment_a["id"], page_no=sheet_a["page_no"], box_nos=[jia],
            handover_page_no="WB-SAME",
        )
        self.assertTrue(ok["ok"])

        loading_service.register_box(self.packing_id, "OTHER-001")
        sheet_b = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_b["id"],
            handover_page_no="WB-SAME",
        )
        loading_service.scan_box(sheet_b["page_no"], "OTHER-001", shipment_id=self.shipment_b["id"])
        reused = loading_service.create_handover(
            self.shipment_b["id"], page_no=sheet_b["page_no"], box_nos=["OTHER-001"],
            handover_page_no="WB-SAME",
        )
        self.assertFalse(reused["ok"])
        self.assertIn("已用于有效交接", reused["message"])

    def test_handover_group_must_match_final_writeoffs(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"])
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])
        loading_service.submit_sheet(page_no, self.shipment_a["id"])

        loading_service.scan_box(page_no, yi, shipment_id=self.shipment_a["id"])
        # 故意漏掉甲：交接箱组与最终核销箱组不一致
        mismatch = loading_service.create_handover(
            self.shipment_a["id"], page_no=page_no, box_nos=[yi])
        self.assertFalse(mismatch["ok"])
        self.assertIn("不一致", mismatch["message"])
        self.assertEqual(mismatch["final_box_nos"], sorted([jia, yi]))

        ok = loading_service.create_handover(
            self.shipment_a["id"], page_no=page_no, box_nos=[jia, yi])
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["handover"]["box_nos"], sorted([jia, yi]))


class TestWriteoffIsolation(LoadingScenarioBase):
    def test_shipment_cannot_writeoff_boxes_from_other_page(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"])
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])

        with self.assertRaises(ValueError):
            loading_service.submit_sheet(page_no, self.shipment_b["id"])
        with self.assertRaises(ValueError):
            loading_service.attach_sheet(page_no, self.shipment_b["id"])
        self.assertEqual(loading_service.list_writeoffs(shipment_id=self.shipment_b["id"]), [])

    def test_redownload_does_not_duplicate_old_writeoffs(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"])
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])
        first = loading_service.submit_sheet(page_no, self.shipment_a["id"])
        self.assertEqual(len(first["writeoffs"]), 1)

        # 重传/重新下载同一页
        loading_service.download_sheet(page_no, shipment_id=self.shipment_a["id"])
        second = loading_service.submit_sheet(page_no, self.shipment_a["id"], box_nos=[jia])
        self.assertTrue(second["ok"])
        self.assertEqual(second["writeoffs"], [])
        self.assertEqual(second["skipped_written"], [jia])
        self.assertEqual(len(loading_service.list_writeoffs(shipment_id=self.shipment_a["id"])), 1)

    def test_packing_export_still_works_and_loading_sheet_export_has_shipment_page(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, handover_page_no="WB-0009")
        rows = loading_service.export_sheet_rows(sheet["page_no"])
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row["页号"], sheet["page_no"])
            self.assertEqual(row["过磅交接页号"], "WB-0009")
        # 每行箱号独立
        self.assertEqual(len({row["箱号"] for row in rows}), 3)


class TestReprintAfterWriteoff(LoadingScenarioBase):
    def test_written_box_is_not_given_new_loading_slot(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"])
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, jia, shipment_id=self.shipment_a["id"])
        loading_service.submit_sheet(page_no, self.shipment_a["id"])

        report = loading_service.report_misprint(page_no, jia, reason="补报错印")
        self.assertFalse(report["ok"])
        self.assertIn("已核销", report["message"])
        self.assertIsNone(report["reprint"])
        self.assertEqual(loading_service.get_box(jia)["status"], BOX_WRITTEN)

        # 已核销箱的打印依据保留在原版本
        old = loading_service.get_sheet(page_no, version=1)
        row = next(r for r in old["rows"] if r["box_no"] == jia)
        self.assertEqual(row["writeoff_status"], "已核销")
        self.assertEqual(loading_service.list_writeoffs(shipment_id=self.shipment_a["id"])[0]["box_no"], jia)

    def test_misprint_scan_row_classified_and_page_waits(self):
        jia, yi, bing = self.register_three_boxes()
        sheet = loading_service.create_sheet(
            self.packing_id, shipment_id=self.shipment_a["id"])
        page_no = sheet["page_no"]
        loading_service.scan_box(page_no, bing, shipment_id=self.shipment_a["id"])
        report = loading_service.report_misprint(page_no, bing, reason="尾号错印")
        self.assertTrue(report["ok"])

        # 错印箱原扫码行保留但被判无效，补印完成后才可继续
        page_status = loading_service.page_status(page_no)
        self.assertFalse(page_status["can_continue"])
        self.assertEqual(page_status["pending_reprint"]["old_box_no"], bing)
        submit = loading_service.submit_sheet(page_no, self.shipment_a["id"])
        self.assertFalse(submit["ok"])
        reasons = {item["box_no"]: item["reason"] for item in submit["excluded"]}
        self.assertIn("错印", reasons[bing])

        done = loading_service.complete_reprint(report["reprint"]["id"], "BING-002R")
        self.assertTrue(done["ok"])
        page_status = loading_service.page_status(page_no)
        self.assertTrue(page_status["can_continue"])
        self.assertIsNotNone(page_status["can_continue_at"])


if __name__ == "__main__":
    unittest.main()
