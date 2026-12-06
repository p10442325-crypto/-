from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .analyzer import PAYLOAD_EXTENSIONS, FileRecord, ScanReport, analyze_directory
from .cleanup import create_clean_copy
from .cli import _format_size


class ModOptimizerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("3DMigoto Mod Optimizer")
        self.root.geometry("1180x740")
        self.report: ScanReport | None = None
        self._records_by_iid: dict[str, FileRecord] = {}
        self._busy = False

        self.folder_var = tk.StringVar()
        self.status_var = tk.StringVar(value="모드 폴더를 선택하고 분석을 눌러주세요.")
        self.summary_var = tk.StringVar(value="아직 분석하지 않았습니다.")

        self._build_ui()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        title = ttk.Label(outer, text="3DMigoto Mod Optimizer", font=("Segoe UI", 16, "bold"))
        title.pack(anchor="w")

        description = ttk.Label(
            outer,
            text=(
                "INI 참조와 파일 용량을 분석합니다. 미참조 후보를 선택해 원본은 그대로 두고 "
                "제외된 복사본을 만들 수 있습니다."
            ),
            wraplength=1100,
        )
        description.pack(anchor="w", pady=(4, 12))

        path_row = ttk.Frame(outer)
        path_row.pack(fill="x", pady=(0, 8))
        ttk.Entry(path_row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="폴더 선택", command=self._choose_folder).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="분석", command=self._analyze).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="JSON 저장", command=self._save_json).pack(side="left", padx=(8, 0))

        action_row = ttk.Frame(outer)
        action_row.pack(fill="x", pady=(0, 8))
        ttk.Button(
            action_row,
            text="선택한 미참조 후보 제외 복사본 만들기",
            command=self._create_clean_copy,
        ).pack(side="left")
        self.xubc7_button = ttk.Button(
            action_row,
            text="BC7 → XUBC7 시험 변환 (미리보기)",
            command=self._xubc7_preview,
        )
        self.xubc7_button.pack(side="left", padx=(8, 0))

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
            "format": ("DDS 정보", 210),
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
                "주의: '참조 없음'은 런타임에서 사용되지 않는다는 보장이 아닙니다. "
                "제외 기능은 새 복사본만 만들며 원본은 수정하지 않습니다. "
                "XUBC7 KTX2는 현재 일반 3DMigoto에서 직접 사용할 수 없는 시험용 출력입니다."
            ),
            foreground="#9a5b00",
            wraplength=1100,
        )
        warning.pack(anchor="w", pady=(8, 0))

    def _choose_folder(self) -> None:
        selected = filedialog.askdirectory(title="3DMigoto 모드 폴더 선택")
        if selected:
            self.folder_var.set(selected)

    def _analyze(self) -> None:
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

            if record.dds_info and record.dds_info.get("valid_header"):
                dds = record.dds_info
                info = f"{dds['width']}×{dds['height']} / {dds['format']} / mip {dds['mip_count']}"
            elif record.extension == ".dds":
                info = "헤더 확인 불가"
            else:
                info = ""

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

    def _xubc7_preview(self) -> None:
        if self._busy:
            return
        if self.report is None:
            messagebox.showinfo("분석 필요", "먼저 모드 폴더를 분석해주세요.")
            return

        basisu = filedialog.askopenfilename(
            title="Basis Universal v2.50 이상 basisu.exe 선택",
            filetypes=[("basisu 실행 파일", "basisu.exe"), ("실행 파일", "*.exe"), ("모든 파일", "*.*")],
        )
        if not basisu:
            return

        parent = filedialog.askdirectory(title="XUBC7 시험 결과를 저장할 위치 선택 (원본 모드 폴더 바깥)")
        if not parent:
            return

        source = Path(self.report.root)
        output_base = Path(parent) / f"{source.name}_xubc7_preview"
        output = output_base
        suffix = 2
        while output.exists():
            output = Path(parent) / f"{source.name}_xubc7_preview_{suffix}"
            suffix += 1

        self._busy = True
        self.xubc7_button.configure(state="disabled")
        self.status_var.set("XUBC7 시험 변환 시작 중... 원본 DDS는 변경하지 않습니다.")

        def report_progress(current: int, total: int, name: str) -> None:
            self.root.after(
                0,
                lambda: self.status_var.set(f"XUBC7 변환 중 {current}/{total}: {name}"),
            )

        def worker() -> None:
            try:
                from .texture_preview import create_xubc7_preview
                result = create_xubc7_preview(
                    self.report,
                    basisu,
                    output,
                    progress_callback=report_progress,
                )
            except Exception as exc:
                self.root.after(0, lambda error=exc: self._xubc7_finished(error=error))
            else:
                self.root.after(0, lambda data=result: self._xubc7_finished(result=data))

        threading.Thread(target=worker, daemon=True).start()

    def _xubc7_finished(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._busy = False
        self.xubc7_button.configure(state="normal")
        if error is not None:
            self.status_var.set("XUBC7 미리보기 실패")
            messagebox.showerror("XUBC7 미리보기 실패", str(error))
            return

        assert result is not None
        self.status_var.set(
            f"XUBC7 미리보기 완료 · 절감 {_format_size(result['saved_bytes'])} ({result['saved_percent']}%)"
        )
        messagebox.showinfo(
            "XUBC7 미리보기 생성 완료",
            f"결과 폴더:\n{result['output_dir']}\n\n"
            f"입력 BC7 크기: {_format_size(result['input_bytes'])}\n"
            f"미리보기 크기: {_format_size(result['output_bytes'])}\n"
            f"절감 크기: {_format_size(result['saved_bytes'])} ({result['saved_percent']}%)\n\n"
            "이 결과는 압축률을 측정하는 시험용 KTX2입니다. 일반 3DMigoto는 KTX2를 직접 읽지 못하므로 "
            "게임 모드로 설치하지 마세요. 원본 DDS는 변경되지 않았습니다.",
        )

    def _save_json(self) -> None:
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
