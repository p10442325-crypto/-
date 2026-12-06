from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .auto_optimize import optimize_mods_folder
from .nahida_viewer import (
    NahidaViewerError,
    find_nahida_desktop_executable,
    launch_model_viewer,
)


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:,.2f} {unit}"
        value /= 1024
    return f"{value:,.2f} TB"


class ModOptimizerApp:
    """Small single-purpose interface for creating a safe optimized Mods copy."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("XXMI Mods Optimizer")
        self.root.geometry("720x330")
        self.root.minsize(620, 300)

        self._busy = False
        self._cancel_event: threading.Event | None = None
        self._output_root: Path | None = None

        self.status_var = tk.StringVar(value="게임의 Mods 폴더를 선택하세요.")
        self.detail_var = tk.StringVar(value="원본은 수정하지 않고 최적화된 전체 복사본을 만듭니다.")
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
            text=(
                "Mods 폴더를 한 번 선택하면 모드를 검색하고 DDS / BUF / IB / VB를 "
                "무손실 압축한 전체 복사본을 만듭니다."
            ),
            wraplength=660,
        ).pack(anchor="w", pady=(8, 18))

        controls = ttk.Frame(outer)
        controls.pack(fill="x")

        self.start_button = ttk.Button(
            controls,
            text="Mods 폴더 선택 및 최적화",
            command=self._start,
        )
        self.start_button.pack(side="left")

        self.viewer_button = ttk.Button(
            controls,
            text="Nahida 모델 뷰어 열기",
            command=self._open_model_viewer,
        )
        self.viewer_button.pack(side="left", padx=(8, 0))

        self.cancel_button = ttk.Button(
            controls,
            text="현재 모드 후 중지",
            command=self._cancel,
            state="disabled",
        )
        self.cancel_button.pack(side="left", padx=(8, 0))

        self.progress = ttk.Progressbar(outer, mode="determinate", maximum=1)
        self.progress.pack(fill="x", pady=(18, 8))

        ttk.Label(
            outer,
            textvariable=self.status_var,
            wraplength=660,
        ).pack(anchor="w")

        ttk.Label(
            outer,
            textvariable=self.detail_var,
            wraplength=660,
        ).pack(anchor="w", pady=(4, 12))

        result_row = ttk.Frame(outer)
        result_row.pack(fill="x", side="bottom")

        ttk.Label(
            result_row,
            textvariable=self.output_var,
            wraplength=520,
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
                "주의: .zst 파일은 Zstandard 지원 커스텀 XXMI 런타임이 필요합니다. "
                "게임에서 정상 로드되는지 확인하기 전에는 원본 Mods를 교체하지 마세요."
            ),
            foreground="#9a5b00",
            wraplength=660,
        ).pack(anchor="w", side="bottom", pady=(16, 10))

    def _open_model_viewer(self) -> None:
        selected = filedialog.askdirectory(title="모델 뷰어에서 열 원본 모드 폴더 선택")
        if not selected:
            return

        executable = find_nahida_desktop_executable()
        if executable is None:
            selected_executable = filedialog.askopenfilename(
                title="Nahida Desktop 실행 파일 선택",
                filetypes=[("Nahida Desktop", "nahida-desktop.exe"), ("실행 파일", "*.exe")],
            )
            if not selected_executable:
                return
            executable = Path(selected_executable)

        try:
            launch_model_viewer(Path(selected), executable=executable)
        except NahidaViewerError as exc:
            messagebox.showerror("모델 뷰어 열기 실패", str(exc))
            return

        self.status_var.set("Nahida Desktop 모델 뷰어 열기 요청 완료")
        self.detail_var.set(str(Path(selected).resolve()))

    def _start(self) -> None:
        if self._busy:
            return

        selected = filedialog.askdirectory(title="게임의 Mods 폴더 선택")
        if not selected:
            return
        mods_root = Path(selected)

        confirmed = messagebox.askyesno(
            "Mods 폴더 최적화",
            f"선택한 폴더:\n{mods_root}\n\n"
            "• 원본 Mods 전체를 같은 폴더 구조로 복사합니다.\n"
            "• 복사본에서만 압축 파일을 만들고 INI 경로를 수정합니다.\n"
            "• 압축 성공한 리소스의 원본 파일은 복사본에서 제거합니다.\n"
            "• 원본 파일과 원본 Mods 폴더는 수정하거나 삭제하지 않습니다.\n"
            "• 모드 하나라도 실패하면 불완전한 결과를 완성본으로 내놓지 않습니다.\n\n"
            "결과는 원본 Mods 폴더 옆에 새 폴더로 저장됩니다.\n"
            "계속할까요?",
        )
        if not confirmed:
            return

        self._busy = True
        self._cancel_event = threading.Event()
        self._output_root = None
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.output_var.set("최적화 작업 중...")
        self.status_var.set("Mods 폴더 검색 중...")
        self.detail_var.set("원본 폴더는 변경하지 않습니다.")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def report_progress(current: int, total: int, source: str, status: str) -> None:
            def update() -> None:
                if status in {"copying_original_tree", "applying_changes_to_copy", "updating_candidate"}:
                    self.cancel_button.configure(state="disabled")
                    self.status_var.set("원본 폴더 구조 복사 및 최적화본 구성 중...")
                    self.detail_var.set(source)
                    return
                self.cancel_button.configure(state="normal")
                self.status_var.set(f"모드 {current}/{total} · {status}")
                self.detail_var.set(source)
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=max(total, 1), value=current)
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
                self.status_var.set(f"모드 {mod_index}/{mod_total} · 파일 처리 중")
                self.detail_var.set(relative_path)
                if total_files > 0:
                    self.progress.stop()
                    self.progress.configure(
                        mode="determinate",
                        maximum=max(total_files, 1),
                        value=current_file,
                    )
            self.root.after(0, update)

        def worker() -> None:
            try:
                result = optimize_mods_folder(
                    mods_root,
                    level=19,
                    max_depth=32,
                    progress_callback=report_progress,
                    file_progress_callback=report_file_progress,
                    cancel_event=self._cancel_event,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._finish(error=error))
            else:
                self.root.after(0, lambda data=result: self._finish(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _cancel(self) -> None:
        if self._cancel_event is None or not self._busy:
            return
        self._cancel_event.set()
        self.cancel_button.configure(state="disabled")
        self.status_var.set("현재 모드가 끝나면 작업을 중지합니다.")
        self.detail_var.set("이미 처리 중인 파일의 안전한 마무리를 기다리는 중입니다.")

    def _finish(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self._cancel_event = None
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=1, value=1)

        if error is not None:
            self.status_var.set("최적화 실패")
            self.detail_var.set(str(error))
            self.output_var.set("결과 폴더가 완성되지 않았습니다.")
            messagebox.showerror("최적화 실패", str(error))
            return

        assert result is not None
        batch = result["batch"]
        summary = batch["summary"]
        self._output_root = Path(result["output_root"])

        if result["status"] == "candidate_ready":
            saved = _format_size(summary["saved_bytes"])
            self.status_var.set("최적화된 전체 Mods 복사본 생성 완료")
            self.detail_var.set(
                f"모드 {summary['mods_succeeded']}개 · 압축 리소스 "
                f"{summary['compressed_files']}개 · 원본 제거 "
                f"{summary.get('original_files_removed', 0)}개 · 예상 절감 {saved} "
                f"({summary['saved_percent']}%)"
            )
            self.output_var.set(str(result["candidate_mods"]))
            self.open_button.configure(state="normal")
            messagebox.showinfo(
                "최적화 완료",
                f"최적화된 Mods 폴더:\n{result['candidate_mods']}\n\n"
                f"처리한 모드: {summary['mods_succeeded']}개\n"
                f"압축 리소스: {summary['compressed_files']}개\n"
                f"최적화 복사본에서 원본 제거: {summary.get('original_files_removed', 0)}개\n"
                f"예상 절감: {saved} ({summary['saved_percent']}%)\n\n"
                "원본 Mods 폴더는 그대로 보존했습니다. "
                "최적화본을 먼저 게임에서 테스트하세요.",
            )
            return

        if result["status"] == "incomplete":
            failures = [
                f"• {item.get('name', '모드')}: {item.get('error') or item.get('status')}"
                for item in batch.get("mods", [])
                if item.get("status") != "success"
            ]
            detail = "\n".join(failures[:12]) or "작업이 취소되었습니다."
            self.status_var.set("일부 모드 실패 · 최적화본 생성 중단")
            self.detail_var.set(detail)
            self.output_var.set(f"진단 보고서: {self._output_root}")
            self.open_button.configure(state="normal")
            messagebox.showwarning(
                "최적화 중단",
                "모든 모드가 성공하지 않아 완성본을 만들지 않았습니다.\n"
                "원본 Mods 폴더는 변경하지 않았습니다.\n\n"
                + detail,
            )
            return

        self.status_var.set("변경할 리소스가 없습니다.")
        self.detail_var.set("정적으로 참조되고 압축 이득이 있는 DDS / BUF / IB / VB를 찾지 못했습니다.")
        self.output_var.set(f"진단 보고서: {self._output_root}")
        self.open_button.configure(state="normal")
        messagebox.showinfo("변경 사항 없음", "최적화할 변경 리소스가 없어 복사본을 만들지 않았습니다.")

    def _open_output(self) -> None:
        if self._output_root is None or not self._output_root.is_dir():
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(self._output_root))  # type: ignore[attr-defined]
            else:
                messagebox.showinfo("결과 폴더", str(self._output_root))
        except OSError as exc:
            messagebox.showerror("폴더 열기 실패", str(exc))


def run_gui() -> None:
    root = tk.Tk()
    ModOptimizerApp(root)
    root.mainloop()
