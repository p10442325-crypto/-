from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .auto_optimize import optimize_mods_folder
from .single_mod import optimize_single_mod_folder
from .restore import restore_mod_folder_contents


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:,.2f} {unit}"
        value /= 1024
    return f"{value:,.2f} TB"


class ModOptimizerApp:
    """Simple interface for optimizing either all mods or one selected mod."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("XXMI Mods Optimizer")
        self.root.geometry("740x350")
        self.root.minsize(650, 320)

        self._busy = False
        self._single_mode = False
        self._cancel_event: threading.Event | None = None
        self._output_path: Path | None = None

        self.status_var = tk.StringVar(value="최적화할 범위를 선택하세요.")
        self.detail_var = tk.StringVar(value="원본 폴더는 변경하지 않습니다.")
        self.output_var = tk.StringVar(value="아직 결과가 없습니다.")

        self._build_ui()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=22)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="XXMI Mods Optimizer",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w")

        ttk.Label(
            outer,
            text="전체 Mods 또는 단일 모드를 최적화하고, 압축 결과를 원래 파일 형식으로 복원할 수 있습니다.",
            wraplength=680,
        ).pack(anchor="w", pady=(7, 18))

        controls = ttk.Frame(outer)
        controls.pack(fill="x")

        self.all_button = ttk.Button(
            controls,
            text="전체 Mods 폴더 선택",
            command=lambda: self._start(single_mod=False),
        )
        self.all_button.pack(side="left")

        self.single_button = ttk.Button(
            controls,
            text="단일 모드 폴더 선택",
            command=lambda: self._start(single_mod=True),
        )
        self.single_button.pack(side="left", padx=(8, 0))

        self.restore_button = ttk.Button(
            controls,
            text="압축 버전 복원",
            command=self._start_restore,
        )
        self.restore_button.pack(side="left", padx=(8, 0))

        self.cancel_button = ttk.Button(
            controls,
            text="중지",
            command=self._cancel,
            state="disabled",
        )
        self.cancel_button.pack(side="right")

        self.progress = ttk.Progressbar(outer, mode="determinate", maximum=1)
        self.progress.pack(fill="x", pady=(20, 10))

        ttk.Label(
            outer,
            textvariable=self.status_var,
            wraplength=680,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")

        ttk.Label(
            outer,
            textvariable=self.detail_var,
            wraplength=680,
        ).pack(anchor="w", pady=(4, 16))

        result_row = ttk.Frame(outer)
        result_row.pack(fill="x", side="bottom")

        ttk.Label(
            result_row,
            textvariable=self.output_var,
            wraplength=540,
        ).pack(side="left", fill="x", expand=True)

        self.open_button = ttk.Button(
            result_row,
            text="결과 폴더 열기",
            command=self._open_output,
            state="disabled",
        )
        self.open_button.pack(side="right", padx=(8, 0))

        ttk.Label(
            outer,
            text=(
                "원본은 보존됩니다. 생성된 .zst 파일은 Zstandard를 지원하는 "
                "커스텀 XXMI 런타임이 필요합니다."
            ),
            foreground="#7a5a24",
            wraplength=680,
        ).pack(anchor="w", side="bottom", pady=(16, 10))

    def _start(self, *, single_mod: bool) -> None:
        if self._busy:
            return

        title = "최적화할 단일 모드 폴더 선택" if single_mod else "게임의 Mods 폴더 선택"
        selected = filedialog.askdirectory(title=title)
        if not selected:
            return

        selected_root = Path(selected)
        scope = (
            f"선택한 모드 하나: {selected_root.name}"
            if single_mod
            else "선택한 Mods 폴더 안에서 검색되는 모든 모드"
        )
        confirmed = messagebox.askyesno(
            "최적화 시작",
            f"{scope}\n\n"
            "원본은 그대로 두고 별도의 최적화 복사본을 만듭니다.\n"
            "계속할까요?",
        )
        if not confirmed:
            return

        self._busy = True
        self._single_mode = single_mod
        self._cancel_event = threading.Event()
        cancel_event = self._cancel_event
        self._output_path = None

        self.all_button.configure(state="disabled")
        self.single_button.configure(state="disabled")
        self.restore_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.output_var.set("작업 중...")
        self.status_var.set("모드 폴더를 확인하고 있습니다.")
        self.detail_var.set("파일과 INI 참조를 검사합니다.")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def report_progress(current: int, total: int, source: str, phase: str) -> None:
            def update() -> None:
                if phase in {
                    "copying_original_tree",
                    "applying_changes_to_copy",
                    "updating_candidate",
                }:
                    self.progress.stop()
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(12)
                    self.cancel_button.configure(state="disabled")
                    self.status_var.set("최적화 복사본을 구성하고 있습니다.")
                    self.detail_var.set("선택한 폴더만 복사하고 검증된 변경 사항을 적용합니다." if self._single_mode else "원본 파일을 복사하고 검증된 변경 사항을 적용합니다.")
                    return

                if phase == "scanning":
                    self.progress.stop()
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(12)
                    self.cancel_button.configure(state="normal")
                    self.status_var.set(f"모드 {current}/{total} 검사 중")
                    self.detail_var.set("모드 파일과 참조 정보를 확인합니다.")
                    return

                labels = {
                    "success": "완료",
                    "failed": "실패",
                    "cancelled": "중지됨",
                }
                self.progress.stop()
                self.progress.configure(
                    mode="determinate",
                    maximum=max(total, 1),
                    value=current,
                )
                if phase == "cancelled" or cancel_event.is_set():
                    self.cancel_button.configure(state="disabled")
                self.status_var.set(
                    f"모드 {current}/{total} · {labels.get(phase, '처리 중')}"
                )
                self.detail_var.set("다음 모드를 확인하고 있습니다.")

            self.root.after(0, update)

        def report_file_progress(
            mod_index: int,
            mod_total: int,
            source: str,
            current_file: int,
            total_files: int,
            relative_path: str,
        ) -> None:
            def update() -> None:
                self.status_var.set(f"모드 {mod_index}/{mod_total} 최적화 중")
                self.detail_var.set("리소스를 압축하고 결과를 검증합니다.")

            self.root.after(0, update)

        def worker() -> None:
            try:
                optimizer = optimize_single_mod_folder if single_mod else optimize_mods_folder
                result = optimizer(
                    selected_root,
                    level=19,
                    max_depth=32,
                    progress_callback=report_progress,
                    file_progress_callback=report_file_progress,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._finish(error=error))
            else:
                self.root.after(0, lambda data=result: self._finish(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _start_restore(self) -> None:
        if self._busy:
            return

        selected = filedialog.askdirectory(
            title="복원할 압축 모드 폴더 선택 (단일 모드 폴더 또는 Mods 폴더)",
        )
        if not selected:
            return

        selected_root = Path(selected)
        confirmed = messagebox.askyesno(
            "압축 버전 복원",
            "선택한 폴더 안의 .dds.zst / .buf.zst / .ib.zst / .vb.zst 파일을 원래 형식으로 복원합니다.\n\n"
            "batch-report.json이나 manifests 폴더는 필요하지 않습니다.\n"
            "선택한 폴더는 변경하지 않고 별도 복원본을 만듭니다.\n"
            "계속할까요?",
        )
        if not confirmed:
            return

        self._busy = True
        self._output_path = None
        self.all_button.configure(state="disabled")
        self.single_button.configure(state="disabled")
        self.restore_button.configure(state="disabled")
        self.cancel_button.configure(state="disabled")
        self.open_button.configure(state="disabled")
        self.output_var.set("복원 작업 중...")
        self.status_var.set("압축 파일을 확인하고 있습니다.")
        self.detail_var.set("폴더 안의 Zstandard 파일을 원래 확장자로 되돌립니다.")
        self.progress.stop()
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def report_progress(current: int, total: int, relative: str) -> None:
            def update() -> None:
                self.progress.stop()
                self.progress.configure(
                    mode="determinate",
                    maximum=max(total, 1),
                    value=current,
                )
                self.status_var.set(f"원래 형식으로 복원 중 {current}/{total}")
                self.detail_var.set(relative)

            self.root.after(0, update)

        def worker() -> None:
            try:
                result = restore_mod_folder_contents(
                    selected_root,
                    progress_callback=report_progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._finish_restore(error=error))
            else:
                self.root.after(0, lambda data=result: self._finish_restore(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_restore(
        self,
        result: dict | None = None,
        error: Exception | None = None,
    ) -> None:
        self._busy = False
        self.all_button.configure(state="normal")
        self.single_button.configure(state="normal")
        self.restore_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=1, value=1)

        if error is not None:
            self.status_var.set("복원에 실패했습니다.")
            self.detail_var.set(str(error).splitlines()[0])
            self.output_var.set("완성된 복원 폴더가 없습니다.")
            self.open_button.configure(state="disabled")
            messagebox.showerror("복원 실패", str(error))
            return

        assert result is not None
        self._output_path = Path(result["restored_candidate"])
        self.status_var.set("압축 버전 복원 완료")
        verification = (
            "SHA-256 검증 완료"
            if result.get("sha256_verified")
            else "매니페스트가 없어 원본 SHA-256 대조는 생략됨"
        )
        self.detail_var.set(
            f"원본 파일 {result['restored_file_count']}개 복원 · "
            f"INI {result['restored_ini_count']}개 참조 복구 · {verification}"
        )
        self.output_var.set(str(self._output_path))
        self.open_button.configure(state="normal")

    def _cancel(self) -> None:
        if self._cancel_event is None or not self._busy:
            return
        self._cancel_event.set()
        self.cancel_button.configure(state="disabled")
        self.status_var.set("현재 작업을 마친 뒤 중지합니다.")
        self.detail_var.set("진행 중인 파일의 안전한 처리를 기다립니다.")

    def _finish(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self._cancel_event = None
        self.all_button.configure(state="normal")
        self.single_button.configure(state="normal")
        self.restore_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=1, value=1)

        if error is not None:
            self.status_var.set("최적화에 실패했습니다.")
            self.detail_var.set(str(error).splitlines()[0])
            self.output_var.set("완성된 최적화 폴더가 없습니다.")
            self.open_button.configure(state="disabled")
            messagebox.showerror("최적화 실패", str(error))
            return

        assert result is not None
        batch = result["batch"]
        summary = batch["summary"]
        output_root_value = result.get("output_root")
        output_root = Path(output_root_value) if output_root_value else None

        if result["status"] == "candidate_ready":
            candidate = Path(result["candidate_mods"])
            self._output_path = candidate
            saved = _format_size(max(0, summary.get("saved_bytes", 0)))
            compressed = summary.get("compressed_files", 0)
            self.status_var.set(
                "단일 모드 최적화 완료" if self._single_mode else "전체 Mods 최적화 완료"
            )
            self.detail_var.set(
                f"압축 리소스 {compressed}개 · 예상 절감 {saved}"
                if not self._single_mode
                else f"선택한 모드만 처리 · 압축 리소스 {compressed}개 · 예상 절감 {saved}"
            )
            self.output_var.set(str(candidate))
            self.open_button.configure(state="normal")
            return

        self._output_path = output_root if output_root and output_root.is_dir() else None
        self.open_button.configure(
            state="normal" if self._output_path is not None else "disabled"
        )

        if result["status"] == "incomplete":
            failed = summary.get("mods_failed", 0)
            cancelled = summary.get("mods_cancelled", 0)
            self.status_var.set("작업이 완료되지 않았습니다.")
            self.detail_var.set(f"실패 {failed}개 · 중지 {cancelled}개")
            self.output_var.set(
                "완성된 결과물이 없습니다. 원본은 그대로 유지했습니다."
                if self._single_mode
                else "진단 보고서는 결과 폴더에 저장했습니다."
            )
            warning = (
                "모든 파일을 처리하지 못해 결과물을 만들지 않았습니다.\n"
                "원본 폴더는 변경하지 않았습니다."
            )
            if not self._single_mode and output_root is not None:
                warning += f"\n\n진단 보고서: {output_root / 'batch-report.json'}"
            messagebox.showwarning("최적화 중단", warning)
            return

        self.status_var.set("압축할 변경 리소스가 없습니다.")
        self.detail_var.set("원본은 그대로 보존했습니다.")
        if self._single_mode:
            self._output_path = None
            self.open_button.configure(state="disabled")
            self.output_var.set("변경할 파일이 없어 별도 결과물을 만들지 않았습니다.")
        else:
            self.output_var.set("검사 결과는 결과 폴더에 저장했습니다.")

    def _open_output(self) -> None:
        if self._output_path is None or not self._output_path.is_dir():
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(self._output_path))  # type: ignore[attr-defined]
            else:
                messagebox.showinfo("최적화 폴더", str(self._output_path))
        except OSError as exc:
            messagebox.showerror("폴더 열기 실패", str(exc))


def run_gui() -> None:
    root = tk.Tk()
    ModOptimizerApp(root)
    root.mainloop()
