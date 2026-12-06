from __future__ import annotations

import json
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .analyzer import PAYLOAD_EXTENSIONS, FileRecord, ScanReport, analyze_directory
from .batch import discover_mod_roots, run_batch
from .cleanup import create_clean_copy
from .cli import _format_size
from .overlay_install import install_runtime_overlay
from .auto_optimize import optimize_mods_folder


class ModOptimizerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("XXMI Mod Optimizer · GIMI / SRMI / ZZMI")
        self.root.geometry("1180x740")
        self.report: ScanReport | None = None
        self._records_by_iid: dict[str, FileRecord] = {}
        self._busy = False
        self._batch_cancel_event: threading.Event | None = None

        self.folder_var = tk.StringVar()
        self.status_var = tk.StringVar(value="모드 폴더를 선택하고 분석을 눌러주세요.")
        self.summary_var = tk.StringVar(value="아직 분석하지 않았습니다.")

        self._build_ui()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        title = ttk.Label(outer, text="XXMI Mod Optimizer · GIMI / SRMI / ZZMI", font=("Segoe UI", 16, "bold"))
        title.pack(anchor="w")

        description = ttk.Label(
            outer,
            text=(
                "GIMI / SRMI / ZZMI 모드를 공통 XXMI 런타임 기준으로 분석합니다. 원본은 그대로 두고 "
                "무손실 압축 미리보기와 XXMI용 후보 폴더를 별도로 만듭니다."
            ),
            wraplength=1100,
        )
        description.pack(anchor="w", pady=(4, 12))

        auto_row = ttk.Frame(outer)
        auto_row.pack(fill="x", pady=(0, 8))
        self.auto_optimize_button = ttk.Button(
            auto_row,
            text="Mods 폴더 전체 복사 최적화",
            command=self._auto_optimize,
        )
        self.auto_optimize_button.pack(side="left")
        ttk.Label(
            auto_row,
            text="Mods 폴더 하나만 고르면 원본 구조를 그대로 복사해 최적화본을 만듭니다. 원본은 건드리지 않습니다.",
        ).pack(side="left", padx=(10, 0))

        path_row = ttk.Frame(outer)
        path_row.pack(fill="x", pady=(0, 8))
        ttk.Entry(path_row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="폴더 선택", command=self._choose_folder).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="분석", command=self._analyze).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="JSON 저장", command=self._save_json).pack(side="left", padx=(8, 0))

        advanced_frame = ttk.LabelFrame(outer, text="고급 도구 · 개별 모드 / 수동 배치")
        advanced_frame.pack(fill="x", pady=(0, 8))
        action_row = ttk.Frame(advanced_frame)
        action_row.pack(fill="x", padx=6, pady=6)
        self.clean_button = ttk.Button(
            action_row,
            text="선택한 미참조 후보 제외 복사본 만들기",
            command=self._create_clean_copy,
        )
        self.clean_button.pack(side="left")
        self.zstd_button = ttk.Button(
            action_row,
            text="Zstandard 무손실 압축 미리보기",
            command=self._zstd_preview,
        )
        self.zstd_button.pack(side="left", padx=(8, 0))
        self.runtime_button = ttk.Button(
            action_row,
            text="커스텀 XXMI 런타임 후보 만들기",
            command=self._runtime_candidate,
        )
        self.runtime_button.pack(side="left", padx=(8, 0))
        self.batch_button = ttk.Button(action_row, text="여러 모드 일괄 처리", command=self._batch_process)
        self.batch_button.pack(side="left", padx=(8, 0))
        self.install_overlay_button = ttk.Button(
            action_row,
            text="수동 변경분 적용",
            command=self._install_overlay,
        )
        self.install_overlay_button.pack(side="left", padx=(8, 0))
        self.batch_cancel_button = ttk.Button(
            action_row, text="배치 중지", command=self._cancel_batch, state="disabled"
        )
        self.batch_cancel_button.pack(side="left", padx=(8, 0))

        summary = ttk.Label(outer, textvariable=self.summary_var, wraplength=1100)
        summary.pack(anchor="w", pady=(0, 8))

        table_frame = ttk.Frame(outer)
        table_frame.pack(fill="both", expand=True)

        columns = ("path", "size", "status", "format", "duplicate", "source")
        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=20,
            selectmode="extended",
        )
        headings = {
            "path": ("파일", 330),
            "size": ("크기", 100),
            "status": ("INI 참조", 150),
            "format": ("리소스 형식", 260),
            "duplicate": ("중복", 85),
            "source": ("참조한 INI", 240),
        }
        for key, (label, width) in headings.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=70, anchor="w")

        self.tree.tag_configure("unreferenced", foreground="#9a5b00")
        y_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, textvariable=self.status_var).pack(side="left")

        warning = ttk.Label(
            outer,
            text=(
                "주의: '참조 없음'은 실제 미사용을 보장하지 않습니다. 기본 XXMI DLL은 .zst를 읽지 못하므로 "
                "Mods 자동 최적화는 Zstandard 커스텀 XXMI 런타임을 적용한 경우에만 사용하세요. 원본 리소스는 자동 삭제하지 않습니다."
            ),
            foreground="#9a5b00",
            wraplength=1100,
        )
        warning.pack(anchor="w", pady=(8, 0))

    def _auto_optimize(self) -> None:
        if self._busy:
            return

        mods_text = filedialog.askdirectory(title="게임의 Mods 폴더 선택")
        if not mods_text:
            return
        mods_root = Path(mods_text)

        confirmed = messagebox.askyesno(
            "Mods 폴더 전체 복사 최적화",
            f"선택한 폴더:\n{mods_root}\n\n"
            "• 하위 폴더를 자동 탐색해 INI가 있는 모드를 모두 찾습니다.\n"
            "• 정적으로 참조되는 DDS / BUF / IB / VB 중 압축 이득이 있는 파일만 무손실 압축합니다.\n"
            "• 원본 Mods 폴더를 같은 폴더 구조와 파일명으로 통째로 복사한 뒤, 복사본에만 변경사항을 반영합니다.\n"
            "• 원본 Mods 폴더와 원본 DDS / BUF / IB / VB는 전혀 수정하거나 삭제하지 않습니다.\n"
            "• PNG 등 원본 보조 파일과 모든 폴더 구조를 복사본에 그대로 보존합니다.\n"
            "• 모드 하나라도 실패하거나 취소되면 불완전한 최적화본을 만들지 않습니다.\n"
            "• 이전 실행으로 INI가 .zst를 가리키고 원본 파일도 남아 있으면, 중복 최적화를 막기 위해 중단합니다.\n\n"
            "완성된 전체 Mods 복사본과 보고서는 원본 Mods 폴더의 상위 폴더에 저장됩니다. 원본은 그대로 남습니다.\n"
            "완성된 복사본은 Zstandard 지원 커스텀 XXMI 런타임에서만 테스트하세요.\n\n"
            "계속할까요?",
        )
        if not confirmed:
            return

        cancel_event = threading.Event()
        self._batch_cancel_event = cancel_event
        self._busy = True
        for button in (
            self.clean_button, self.zstd_button, self.runtime_button,
            self.batch_button, self.install_overlay_button, self.auto_optimize_button,
        ):
            button.configure(state="disabled")
        self.batch_cancel_button.configure(state="normal")
        self.status_var.set("Mods 전체 검색 및 원본 구조 복사 시작...")

        def report_progress(current: int, total: int, source: str, status: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(
                    f"자동 처리 {current}/{total} · {status}: {source}"
                ),
            )

        def report_file_progress(
            mod_index: int, mod_total: int, source: str,
            current_file: int, total_files: int, relative_path: str,
        ) -> None:
            if total_files <= 0:
                label = f"모드 {mod_index}/{mod_total} · {relative_path}"
            else:
                label = (
                    f"모드 {mod_index}/{mod_total} · 파일 "
                    f"{current_file}/{total_files} · {relative_path}"
                )
            self.root.after(0, lambda text=label: self.status_var.set(text))

        def worker() -> None:
            try:
                result = optimize_mods_folder(
                    mods_root,
                    level=19,
                    max_depth=32,
                    progress_callback=report_progress,
                    file_progress_callback=report_file_progress,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._auto_optimize_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._auto_optimize_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _auto_optimize_finished(
        self,
        result: dict | None = None,
        error: Exception | None = None,
    ) -> None:
        self._busy = False
        self._batch_cancel_event = None
        for button in (
            self.clean_button, self.zstd_button, self.runtime_button,
            self.batch_button, self.install_overlay_button, self.auto_optimize_button,
        ):
            button.configure(state="normal")
        self.batch_cancel_button.configure(state="disabled")

        if error is not None:
            self.status_var.set("Mods 자동 최적화 실패")
            messagebox.showerror("Mods 자동 최적화 실패", str(error))
            return

        assert result is not None
        batch = result["batch"]
        summary = batch["summary"]
        output_root = result["output_root"]
        self.status_var.set(
            f"Mods 자동 처리 완료 · 모드 {summary['mods_succeeded']}/{summary['mods_total']}개 · "
            f"변경 파일 {summary['changed_files']}개"
        )

        message = (
            f"Mods 폴더:\n{result['mods_root']}\n\n"
            f"검색한 모드: {summary['mods_total']}개\n"
            f"처리 성공: {summary['mods_succeeded']}개 / 실패: {summary['mods_failed']}개 / "
            f"취소: {summary['mods_cancelled']}개\n"
            f"압축된 리소스: {summary['compressed_files']}개\n"
            f"변경 파일: {summary['changed_files']}개\n"
            f"예상 리소스 절감: {_format_size(summary['saved_bytes'])} "
            f"({summary['saved_percent']}%)\n\n"
            f"결과 및 백업:\n{output_root}\n"
        )

        if result["status"] == "candidate_ready":
            deployment = result["deployment"]
            message += (
                "\n<전체 Mods 복사본 생성 완료>\n"
                f"최적화된 전체 Mods 폴더:\n{result['candidate_mods']}\n\n"
                f"복사본에 반영한 변경 파일: {deployment['installed_count']}개\n"
                f"복사본의 기존 참조 파일 검사: {deployment['required_existing_files_checked']}개\n"
                f"변경 전 INI 백업:\n{deployment['backup_directory']}\n\n"
                "선택한 원본 Mods 폴더는 전혀 수정하지 않았습니다. "
                "먼저 이 복사본을 커스텀 런타임으로 테스트한 뒤, 정상 동작을 확인했을 때만 "
                "기존 Mods를 백업하고 복사본으로 교체하세요."
            )
            messagebox.showinfo("최적화된 Mods 복사본 생성 완료", message)
        elif result["status"] == "incomplete":
            failed = [
                f"• {item.get('name', '모드')}: {item.get('error') or item.get('status')}"
                for item in batch.get("mods", [])
                if item.get("status") != "success"
            ]
            message += (
                "\n<안전 설치 생략>\n"
                "하나 이상의 모드가 실패하거나 취소되어 완성된 Mods 복사본을 만들지 않았습니다. "
                "선택한 원본 Mods 폴더는 변경하지 않았습니다.\n\n"
                + "\n".join(failed[:15])
            )
            messagebox.showwarning("일부 모드 처리 실패 · 설치하지 않음", message)
        else:
            message += (
                "\n<변경 사항 없음>\n"
                "압축 이득이 있는 정적 참조 리소스가 없어 Mods 폴더를 변경하지 않았습니다."
            )
            messagebox.showinfo("Mods 자동 검사 완료", message)

    def _batch_process(self) -> None:
        if self._busy:
            return

        parent = filedialog.askdirectory(title="여러 모드가 들어 있는 상위 폴더 선택")
        if not parent:
            return
        action_text = simpledialog.askstring(
            "일괄 작업 종류",
            "작업 입력: analyze(분석), preview(압축 미리보기), runtime(런타임 후보)",
            initialvalue="runtime",
            parent=self.root,
        )
        if action_text is None:
            return
        action_map = {
            "analyze": "analyze", "preview": "preview", "runtime": "runtime",
            "분석": "analyze", "미리보기": "preview", "런타임": "runtime",
        }
        action = action_map.get(action_text.strip().casefold())
        if action is None:
            messagebox.showwarning("작업 종류", "analyze, preview, runtime 중 하나를 입력해주세요.")
            return

        output_parent = filedialog.askdirectory(title="배치 결과를 저장할 위치 선택")
        if not output_parent:
            return
        depth_text = simpledialog.askstring(
            "검색 깊이", "상위 폴더에서 몇 단계까지 검색할까요? (1~8)",
            initialvalue="2", parent=self.root,
        )
        if depth_text is None:
            return
        try:
            depth = int(depth_text)
        except ValueError:
            messagebox.showwarning("검색 깊이", "검색 깊이는 1~8 사이의 숫자여야 합니다.")
            return
        if not 1 <= depth <= 8:
            messagebox.showwarning("검색 깊이", "검색 깊이는 1~8 사이여야 합니다.")
            return

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = Path(output_parent) / f"XXMI_Batch_{stamp}"
        suffix = 2
        while output.exists():
            output = Path(output_parent) / f"XXMI_Batch_{stamp}_{suffix}"
            suffix += 1

        cancel_event = threading.Event()
        self._batch_cancel_event = cancel_event
        self._busy = True
        for button in (self.clean_button, self.zstd_button, self.runtime_button, self.batch_button, self.install_overlay_button, self.auto_optimize_button):
            button.configure(state="disabled")
        self.batch_cancel_button.configure(state="normal")
        self.status_var.set("모드 폴더 검색 및 일괄 처리 시작...")

        def report_progress(current: int, total: int, source: str, status: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(f"배치 {current}/{total} · {status}: {source}"),
            )

        def report_file_progress(
            mod_index: int, mod_total: int, source: str,
            current_file: int, total_files: int, relative_path: str,
        ) -> None:
            status = (
                f"모드 {mod_index}/{mod_total} · {relative_path}"
                if total_files <= 0
                else f"모드 {mod_index}/{mod_total} · 파일 {current_file}/{total_files} · {relative_path}"
            )
            self.root.after(0, lambda text=status: self.status_var.set(text))

        def worker() -> None:
            try:
                roots = discover_mod_roots(parent, max_depth=depth)
                result = run_batch(
                    roots, output, action=action, level=19,
                    hash_duplicates=(action == "analyze"),
                    progress_callback=report_progress, cancel_event=cancel_event,
                    source_parent=parent, file_progress_callback=report_file_progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._batch_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._batch_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _cancel_batch(self) -> None:
        if self._batch_cancel_event is None:
            return
        self._batch_cancel_event.set()
        self.batch_cancel_button.configure(state="disabled")
        self.status_var.set("현재 처리 중인 모드를 마친 뒤 다음 모드부터 중지합니다.")

    def _batch_finished(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self._batch_cancel_event = None
        for button in (self.clean_button, self.zstd_button, self.runtime_button, self.batch_button, self.install_overlay_button, self.auto_optimize_button):
            button.configure(state="normal")
        self.batch_cancel_button.configure(state="disabled")
        if error is not None:
            self.status_var.set("일괄 처리 실패")
            messagebox.showerror("일괄 처리 실패", str(error))
            return

        assert result is not None
        summary = result["summary"]
        self.status_var.set(
            f"일괄 처리 완료 · 성공 {summary['mods_succeeded']}개 · "
            f"실패 {summary['mods_failed']}개 · 취소 {summary['mods_cancelled']}개"
        )
        message = (
            f"작업: {result['action']}\n"
            f"성공 {summary['mods_succeeded']}개 / 실패 {summary['mods_failed']}개 / "
            f"취소 {summary['mods_cancelled']}개\n"
            f"파일 {summary['file_count']}개 / INI {summary['ini_count']}개\n"
            f"원본 합계: {_format_size(summary['original_bytes'])}\n"
        )
        if result["action"] == "runtime":
            message += (
                f"변경 파일: {summary['changed_files']}개 · 추가 파일 크기: {_format_size(summary['output_bytes'])}\n"
                f"원본 리소스 교체 시 예상 절감: {_format_size(summary['saved_bytes'])} "
                f"({summary['saved_percent']}%)\n"
            )
        elif result["action"] == "preview":
            message += (
                f"미리보기 출력: {_format_size(summary['output_bytes'])}\n"
                f"미리보기 절감: {_format_size(summary['saved_bytes'])} ({summary['saved_percent']}%)\n"
            )
        message += (
            f"\n결과 폴더: {result['output_root']}\n"
            f"JSON 보고서: {result['json_report']}\n"
            f"CSV 보고서: {result['csv_report']}\n\n"
        )
        if result.get("install_tree"):
            message += (
                f"기존 게임 Mods에 병합할 변경분: {result['install_tree']}\n"
                "아래의 '런타임 변경분 안전 설치' 버튼을 사용하세요. 기존 폴더를 대체하지 않고 변경 파일만 병합합니다.\n"
                "설치 전 PNG 등 기존 참조 파일이 모두 있는지 검사하고, 없으면 아무것도 변경하지 않습니다.\n"
                f"원본 리소스 삭제 목록(인게임 확인 후 사용): {result['remove_originals_list']}\n\n"
            )
        if result.get("preview_tree"):
            message += (
                f"비설치용 압축 미리보기: {result['preview_tree']}\n"
                "이 결과는 게임 Mods에 복사하지 마세요.\n\n"
            )
        message += "원본 모드 폴더는 변경하지 않았습니다."
        messagebox.showinfo("일괄 처리 결과", message)

    def _install_overlay(self) -> None:
        if self._busy:
            return

        batch_root_text = filedialog.askdirectory(
            title="런타임 배치 결과 폴더 선택 (batch-report.json이 있는 폴더)"
        )
        if not batch_root_text:
            return

        batch_root = Path(batch_root_text)
        report_path = batch_root / "batch-report.json"
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            messagebox.showerror(
                "배치 결과 확인",
                f"batch-report.json을 읽지 못했습니다. 런타임 배치 결과 폴더를 선택해주세요.\n\n{exc}",
            )
            return

        if report.get("action") != "runtime":
            messagebox.showwarning("작업 종류", "선택한 폴더는 런타임 배치 결과가 아닙니다.")
            return

        layout_root = Path(report["layout_root"]) if report.get("layout_root") else None
        initial_dir = layout_root if layout_root and layout_root.is_dir() else Path.home()
        target_text = filedialog.askdirectory(
            title=(
                "설치 대상 상위 폴더 선택 (배치 때 선택한 폴더와 같은 모드 폴더 구조가 들어 있는 위치)"
            ),
            initialdir=str(initial_dir),
        )
        if not target_text:
            return

        successful_mods = sum(1 for item in report.get("mods", []) if item.get("status") == "success")
        confirmed = messagebox.askyesno(
            "런타임 변경분 안전 설치",
            f"설치 대상:\n{target_text}\n\n"
            f"성공한 모드: {successful_mods}개\n"
            "• 기존 PNG, 원본 버퍼 등 INI가 참조하는 파일이 모두 있는지 먼저 검사합니다.\n"
            "• 누락 파일이 하나라도 있으면 설치를 중단하고 아무것도 바꾸지 않습니다.\n"
            "• 변경되는 INI와 이미 존재하는 대상 파일은 배치 결과 폴더 안에 백업합니다.\n"
            "• 새 .zst 파일과 변경된 INI만 병합하며 Mods 폴더 전체를 교체하지 않습니다.\n"
            "• 원본 DDS / BUF / IB / VB는 삭제하지 않습니다.\n\n"
            "계속할까요?",
        )
        if not confirmed:
            return

        self._busy = True
        for button in (
            self.clean_button, self.zstd_button, self.runtime_button,
            self.batch_button, self.install_overlay_button, self.auto_optimize_button,
        ):
            button.configure(state="disabled")
        self.batch_cancel_button.configure(state="disabled")
        self.status_var.set("기존 리소스 사전 검사 및 변경분 설치 중...")

        def progress(current: int, total: int, relative: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(
                    f"안전 설치 {current}/{total} · {relative}"
                ),
            )

        def worker() -> None:
            try:
                result = install_runtime_overlay(
                    batch_root,
                    target_text,
                    progress_callback=progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._overlay_install_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._overlay_install_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _overlay_install_finished(
        self,
        result: dict | None = None,
        error: Exception | None = None,
    ) -> None:
        self._busy = False
        for button in (
            self.clean_button, self.zstd_button, self.runtime_button,
            self.batch_button, self.install_overlay_button, self.auto_optimize_button,
        ):
            button.configure(state="normal")
        if error is not None:
            self.status_var.set("런타임 변경분 설치 중단")
            messagebox.showerror("런타임 변경분 설치 중단", str(error))
            return

        assert result is not None
        self.status_var.set(
            f"런타임 변경분 설치 완료 · {result['installed_count']}개 파일 · "
            f"기존 파일 검사 {result['required_existing_files_checked']}개"
        )
        messagebox.showinfo(
            "런타임 변경분 설치 완료",
            f"설치 파일: {result['installed_count']}개\n"
            f"기존 참조 파일 검사: {result['required_existing_files_checked']}개\n"
            f"백업 폴더:\n{result['backup_directory']}\n\n"
            "게임에서 해당 모드가 정상 로드되는지 확인할 때까지 원본 DDS / BUF / IB / VB는 삭제하지 마세요.",
        )

    def _choose_folder(self) -> None:
        if self._busy:
            return
        selected = filedialog.askdirectory(title="GIMI / SRMI / ZZMI 모드 폴더 선택")
        if selected:
            self.folder_var.set(selected)

    def _analyze(self) -> None:
        if self._busy:
            return
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showinfo("폴더 선택", "먼저 모드 폴더를 선택해주세요.")
            return

        self.status_var.set("분석 중입니다. 같은 크기의 파일은 완전 중복 확인을 위해 해시를 계산합니다...")
        self.root.update_idletasks()
        try:
            self.report = analyze_directory(folder, hash_duplicates=True)
        except Exception as exc:
            self.report = None
            self.status_var.set("분석 실패")
            messagebox.showerror("분석 실패", str(exc))
            return

        for item in self.tree.get_children():
            self.tree.delete(item)
        self._records_by_iid.clear()

        for index, record in enumerate(self.report.files):
            if record.reference_status == "referenced":
                status = "참조됨"
            elif record.reference_status == "unreferenced":
                status = "참조 없음(확인)"
            else:
                status = "판정 보류"

            if record.extension == ".dds":
                if record.dds_info and record.dds_info.get("valid_header"):
                    dds = record.dds_info
                    info = f"DDS · {dds['width']}×{dds['height']} / {dds['format']} / mip {dds['mip_count']}"
                else:
                    info = "DDS · 헤더 확인 불가"
            else:
                info = {
                    ".buf": "BUF · 버퍼 데이터",
                    ".ib": "IB · 인덱스 버퍼",
                    ".vb": "VB · 버텍스 버퍼",
                }.get(record.extension, record.extension.upper() if record.extension.startswith(".") else record.extension)

            duplicate = f"{record.duplicate_count}개 동일" if record.duplicate_count > 1 else ""
            source = ", ".join(record.referenced_by)
            iid = str(index)
            tags = ("unreferenced",) if record.reference_status == "unreferenced" else ()
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(record.path, _format_size(record.size_bytes), status, info, duplicate, source),
                tags=tags,
            )
            self._records_by_iid[iid] = record

        self.summary_var.set(
            f"전체 {_format_size(self.report.total_bytes)} · 파일 {self.report.file_count}개 · "
            f"INI {self.report.ini_count}개 · 참조 확인 {self.report.referenced_file_count}개 · "
            f"미참조 후보 {self.report.unreferenced_candidate_count}개 · "
            f"완전 중복 파일 {self.report.duplicate_file_count}개"
        )
        note = f"분석 완료: {self.report.file_count}개 파일"
        if self.report.diagnostics:
            note += f" / 참고 메시지 {len(self.report.diagnostics)}개"
        self.status_var.set(note)

    def _create_clean_copy(self) -> None:
        if self._busy:
            return
        if self.report is None:
            messagebox.showinfo("분석 필요", "먼저 모드 폴더를 분석해주세요.")
            return

        selected_iids = self.tree.selection()
        if not selected_iids:
            messagebox.showinfo(
                "파일 선택",
                "표에서 제외할 '참조 없음(확인)' 파일을 선택해주세요. 여러 파일은 Ctrl 또는 Shift로 선택할 수 있습니다.",
            )
            return

        selected_records = [self._records_by_iid[iid] for iid in selected_iids]
        invalid = [
            record.path
            for record in selected_records
            if record.reference_status != "unreferenced" or record.extension not in PAYLOAD_EXTENSIONS
        ]
        if invalid:
            messagebox.showwarning(
                "선택 확인",
                "미참조 후보로 표시된 DDS / BUF / IB / VB 파일만 선택할 수 있습니다:\n\n"
                + "\n".join(invalid),
            )
            return

        excluded = {record.path for record in selected_records}
        removed_bytes = sum(record.size_bytes for record in selected_records)
        preview = "\n".join(
            f"• {record.path} ({_format_size(record.size_bytes)})" for record in selected_records[:12]
        )
        if len(selected_records) > 12:
            preview += f"\n외 {len(selected_records) - 12}개"

        confirmed = messagebox.askyesno(
            "별도 복사본 생성",
            "다음 파일을 제외한 새 모드 폴더를 만듭니다.\n\n"
            f"{preview}\n\n"
            f"예상 제외 크기: {_format_size(removed_bytes)}\n\n"
            "원본 폴더는 변경하지 않습니다. 정적 INI 분석은 런타임 미사용을 보장하지 않으므로 "
            "새 복사본을 게임에서 테스트해야 합니다.\n\n계속할까요?",
        )
        if not confirmed:
            return

        parent = filedialog.askdirectory(title="복사본을 저장할 위치 선택 (원본 모드 폴더 바깥)")
        if not parent:
            return

        source = Path(self.report.root)
        output_base = Path(parent) / f"{source.name}_cleaned"
        output = output_base
        suffix = 2
        while output.exists():
            output = Path(parent) / f"{source.name}_cleaned_{suffix}"
            suffix += 1

        try:
            result = create_clean_copy(self.report, output, excluded)
        except Exception as exc:
            messagebox.showerror("복사 실패", str(exc))
            self.status_var.set("복사본 생성 실패")
            return

        self.status_var.set(
            f"복사본 생성 완료: {_format_size(result.copied_bytes)} · 제외 {_format_size(result.removed_bytes)}"
        )
        messagebox.showinfo(
            "복사본 생성 완료",
            f"새 폴더:\n{result.output}\n\n"
            f"원본 크기: {_format_size(result.original_bytes)}\n"
            f"복사본 크기: {_format_size(result.copied_bytes)}\n"
            f"제외된 크기: {_format_size(result.removed_bytes)}\n\n"
            "원본은 그대로 유지됩니다. 새 폴더를 게임에서 확인한 뒤 사용하세요.",
        )

    def _zstd_preview(self) -> None:
        if self._busy:
            return
        if self.report is None:
            messagebox.showinfo("분석 필요", "먼저 모드 폴더를 분석해주세요.")
            return

        parent = filedialog.askdirectory(
            title="Zstandard 미리보기 패키지를 저장할 위치 선택 (원본 모드 폴더 바깥)"
        )
        if not parent:
            return

        report_snapshot = self.report
        source = Path(report_snapshot.root)
        output = Path(parent) / f"{source.name}_zstd_preview"
        suffix = 2
        while output.exists():
            output = Path(parent) / f"{source.name}_zstd_preview_{suffix}"
            suffix += 1

        self._busy = True
        self.clean_button.configure(state="disabled")
        self.zstd_button.configure(state="disabled")
        self.auto_optimize_button.configure(state="disabled")
        self.status_var.set("Zstandard 무손실 압축 및 복원 검증 중... 원본 파일은 변경하지 않습니다.")

        def report_progress(current: int, total: int, name: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(f"Zstandard 검증 중 {current}/{total}: {name}"),
            )

        def worker() -> None:
            try:
                from .zstd_preview import create_zstd_preview
                result = create_zstd_preview(
                    report_snapshot,
                    output,
                    level=19,
                    progress_callback=report_progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._zstd_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._zstd_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _zstd_finished(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self.clean_button.configure(state="normal")
        self.zstd_button.configure(state="normal")
        self.auto_optimize_button.configure(state="normal")
        if error is not None:
            self.status_var.set("Zstandard 미리보기 실패")
            messagebox.showerror("Zstandard 미리보기 실패", str(error))
            return

        assert result is not None
        self.status_var.set(
            f"Zstandard 미리보기 완료 · 전체 폴더 절감 {_format_size(result['saved_bytes'])} "
            f"({result['saved_percent']}%)"
        )
        messagebox.showinfo(
            "Zstandard 미리보기 생성 완료",
            f"결과 폴더:\n{result['output']}\n\n"
            f"원본 폴더 크기: {_format_size(result['original_bytes'])}\n"
            f"미리보기 출력 폴더 크기: {_format_size(result['output_bytes'])}\n"
            f"전체 폴더 절감(미참조 리소스도 압축 시도): "
            f"{_format_size(result['saved_bytes'])} ({result['saved_percent']}%)\n\n"
            f"압축한 리소스: {result['compressed_asset_files']}개 · 원본 유지: {result['raw_asset_files']}개\n"
            f"정적 INI 참조 리소스만 비교한 절감률(런타임 후보와 직접 비교): "
            f"{_format_size(result['static_ini_referenced_asset_saved_bytes'])} "
            f"({result['static_ini_referenced_asset_saved_percent']}%)\n\n"
            "미리보기는 INI 미참조 DDS / BUF / IB / VB도 압축을 시도합니다. "
            "반면 런타임 후보는 미참조 리소스를 안전을 위해 원본으로 유지합니다. "
            "따라서 두 결과의 '전체 폴더 절감률'은 달라도 정상이며, "
            "정적 INI 참조 리소스 절감률을 서로 비교해야 합니다.\n\n"
            "모든 압축 파일은 SHA-256 복원 검증을 통과했습니다. "
            "이 미리보기는 게임에 바로 넣을 수 없으며, 원본 모드는 변경하지 않았습니다.",
        )

    def _runtime_candidate(self) -> None:
        if self._busy:
            return
        if self.report is None:
            messagebox.showinfo("분석 필요", "먼저 모드 폴더를 분석해주세요.")
            return

        parent = filedialog.askdirectory(
            title="커스텀 런타임 후보 폴더를 저장할 위치 선택 (원본 모드 폴더 바깥)"
        )
        if not parent:
            return

        report_snapshot = self.report
        source = Path(report_snapshot.root)
        output = Path(parent) / f"{source.name}_runtime_candidate"
        suffix = 2
        while output.exists():
            output = Path(parent) / f"{source.name}_runtime_candidate_{suffix}"
            suffix += 1

        confirmed = messagebox.askyesno(
            "커스텀 런타임 후보 생성",
            "INI에서 정적으로 참조되는 DDS / BUF / IB / VB 파일만 Zstandard로 압축합니다.\n\n"
            "압축이 실제로 작아지고 SHA-256 복원 검증을 통과한 파일만 .zst로 저장하며, "
            "해당 파일을 가리키는 INI 경로에만 .zst가 추가됩니다.\n\n"
            "미참조 파일은 안전을 위해 원본 상태로 둡니다.\n\n"
            "중요: 이 폴더는 아직 일반 XXMI/3DMigoto에서 작동하지 않습니다. "
            "전용 런타임 DLL 패치가 별도로 필요합니다. 원본은 수정하지 않습니다.\n\n계속할까요?",
        )
        if not confirmed:
            return

        self._busy = True
        self.clean_button.configure(state="disabled")
        self.zstd_button.configure(state="disabled")
        self.runtime_button.configure(state="disabled")
        self.auto_optimize_button.configure(state="disabled")
        self.status_var.set("커스텀 런타임 후보 생성 중... 원본 파일은 변경하지 않습니다.")

        def report_progress(current: int, total: int, name: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(f"런타임 후보 생성 중 {current}/{total}: {name}"),
            )

        def worker() -> None:
            try:
                from .runtime_package import create_runtime_candidate
                result = create_runtime_candidate(
                    report_snapshot,
                    output,
                    level=19,
                    progress_callback=report_progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._runtime_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._runtime_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _runtime_finished(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self.clean_button.configure(state="normal")
        self.zstd_button.configure(state="normal")
        self.runtime_button.configure(state="normal")
        self.auto_optimize_button.configure(state="normal")
        if error is not None:
            self.status_var.set("커스텀 런타임 후보 생성 실패")
            messagebox.showerror("커스텀 런타임 후보 생성 실패", str(error))
            return

        assert result is not None
        self.status_var.set(
            f"런타임 후보 생성 완료 · 전체 폴더 절감 {_format_size(result['saved_bytes'])} "
            f"({result['saved_percent']}%)"
        )
        messagebox.showinfo(
            "커스텀 런타임 후보 생성 완료",
            f"결과 폴더:\n{result['output']}\n\n"
            f"원본 폴더 크기: {_format_size(result['original_bytes'])}\n"
            f"런타임 후보 출력 폴더 크기: {_format_size(result['output_bytes'])}\n"
            f"전체 폴더 절감(미참조 리소스는 원본 유지): "
            f"{_format_size(result['saved_bytes'])} ({result['saved_percent']}%)\n\n"
            f"압축 파일: {result['compressed_files']}개\n"
            f"원본 유지: {result['raw_fallback_files'] + result['unreferenced_payload_files_left_raw'] + result['runtime_limit_fallback_files']}개\n"
            f"런타임 512 MiB 한도 초과로 원본 유지: {result['runtime_limit_fallback_files']}개\n"
            f"정적 INI 참조 리소스 절감률(미리보기와 직접 비교): "
            f"{_format_size(result['static_ini_referenced_payload_saved_bytes'])} "
            f"({result['static_ini_referenced_payload_saved_percent']}%)\n\n"
            "런타임 후보는 INI에서 정적으로 참조된 리소스만 압축하며, 미참조 DDS / BUF / IB / VB는 "
            "안전상 원본 그대로 복사합니다. 따라서 미참조 파일까지 압축하는 미리보기보다 "
            "전체 폴더 절감률이 낮게 나오는 것이 정상입니다. 두 기능의 압축 성능 비교에는 "
            "위의 '정적 INI 참조 리소스 절감률'을 사용하세요.\n\n"
            "INI는 압축에 성공한 파일만 .zst 경로로 바뀌었습니다. 원본 모드는 그대로 유지됩니다.\n\n"
            "XXMI 공통 런타임 후보입니다. GIMI/SRMI/ZZMI에서의 실제 로딩 호환성은 각 임포터별 확인이 필요합니다.",
        )

    def _save_json(self) -> None:
        if self._busy:
            return
        if self.report is None:
            messagebox.showinfo("분석 필요", "먼저 모드 폴더를 분석해주세요.")
            return

        destination = filedialog.asksaveasfilename(
            title="분석 보고서 저장",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
            initialfile="mod-optimizer-report.json",
        )
        if not destination:
            return
        try:
            self.report.write_json(Path(destination))
        except OSError as exc:
            messagebox.showerror("저장 실패", str(exc))
            return
        self.status_var.set(f"보고서 저장 완료: {destination}")


def run_gui() -> None:
    root = tk.Tk()
    ModOptimizerApp(root)
    root.mainloop()
