from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .analyzer import ScanReport, analyze_directory
from .cli import _format_size


class ModOptimizerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("3DMigoto Mod Optimizer")
        self.root.geometry("1100x680")
        self.report: ScanReport | None = None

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
            text="INI 참조, DDS / BUF / IB 용량, 미참조 후보와 완전 중복 파일을 검사합니다. 파일은 수정하거나 삭제하지 않습니다.",
            wraplength=1000,
        )
        description.pack(anchor="w", pady=(4, 12))

        path_row = ttk.Frame(outer)
        path_row.pack(fill="x", pady=(0, 8))
        ttk.Entry(path_row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="폴더 선택", command=self._choose_folder).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="분석", command=self._analyze).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="JSON 저장", command=self._save_json).pack(side="left", padx=(8, 0))

        summary = ttk.Label(outer, textvariable=self.summary_var, wraplength=1000)
        summary.pack(anchor="w", pady=(0, 8))

        table_frame = ttk.Frame(outer)
        table_frame.pack(fill="both", expand=True)

        columns = ("path", "size", "status", "format", "duplicate", "source")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=20)
        headings = {
            "path": ("파일", 330),
            "size": ("크기", 100),
            "status": ("INI 참조", 150),
            "format": ("DDS 정보", 190),
            "duplicate": ("중복", 85),
            "source": ("참조한 INI", 220),
        }
        for key, (label, width) in headings.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=70, anchor="w")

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
            text="'참조 없음'은 삭제 확정이 아닙니다. 동적 참조나 외부 설정이 있을 수 있으므로 원본 백업 후 직접 확인하세요.",
            foreground="#9a5b00",
            wraplength=1000,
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
            self.status_var.set("분석 실패")
            messagebox.showerror("분석 실패", str(exc))
            return

        for item in self.tree.get_children():
            self.tree.delete(item)

        for record in self.report.files:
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
            self.tree.insert(
                "",
                "end",
                values=(record.path, _format_size(record.size_bytes), status, info, duplicate, source),
            )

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
