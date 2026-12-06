# 3DMigoto Mod Optimizer

3DMigoto / GIMI 모드 폴더를 **안전하게 분석하고, 테스트용으로 압축 결과를 비교하는 Windows 도구**입니다.

현재 버전은 원본 모드를 수정하지 않는 분석·미리보기 단계입니다. XUBC7 출력 KTX2는 일반 3DMigoto에서 직접 사용할 수 없으며, 게임에 설치 가능한 압축 모드를 만들려면 별도의 런타임 통합이 필요합니다.

## 현재 기능 (v0.3.0-alpha1)

- 모드 폴더 재귀 스캔
- INI의 정적 filename 참조 분석
- DDS / BUF / IB / VB 및 기타 확장자별 용량 집계
- DDS 헤더에서 해상도, 밉맵 수, DXGI / FourCC 포맷 확인
- SHA-256 기반 완전 중복 파일 확인
- GUI 및 JSON 분석 보고서
- 사용자가 선택한 미참조 후보를 제외한 별도 복사본 생성 (원본 보존)
- Basis Universal v2.50+를 이용한 BC7 DDS → XUBC7 KTX2 시험 변환
- 변환 결과의 KTX2 헤더, XUBC7 DFD 모델, 해상도, 밉맵 수 검증
- 변환 전후 텍스처 크기 비교 보고서 생성

## 설치 및 실행

Python 3.10 이상이 필요합니다. GUI에는 Tkinter를 사용합니다.

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
~~~

## 기본 GUI 사용법

1. **폴더 선택**으로 모드 폴더를 지정합니다.
2. **분석**을 눌러 INI 참조와 리소스 정보를 확인합니다.
3. "참조 없음(확인)" 후보를 선택하면 별도 복사본에서만 제외할 수 있습니다.
4. BC7 텍스처를 실험하려면 **BC7 → XUBC7 시험 변환**을 누르고 Basis Universal v2.50+의 basisu.exe와 출력 위치를 지정합니다.

모든 출력은 원본 모드 폴더 바깥의 새 폴더에 생성됩니다.

## XUBC7 텍스처 시험 변환

Basis Universal v2.50 이상을 별도로 준비하고 basisu.exe 경로를 지정합니다.

~~~powershell
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --xubc7-preview --basisu "C:\Tools\basisu.exe" --output "D:\Temp\MyMod_xubc7_preview"
~~~

현재 변환 설정:

- 입력: BC7_UNORM / BC7_UNORM_SRGB DDS
- 출력: 별도 폴더의 XUBC7 KTX2
- 품질: quality 100 (XUBC7 DCT 손실 압축 비활성화)
- BC7 인코더: bc7e_scalar 품질 레벨 4
- 스트라이프: 1 (파일 크기 우선)
- UNORM 텍스처는 linear, sRGB 텍스처는 기본 sRGB 경로 사용
- 원본 DDS와 INI는 변경하지 않음

**품질 관련 한계:** XUBC7의 quality 100은 XUBC7 내부에서 생성된 BC7 블록을 무손실로 저장한다는 뜻입니다. 기존 DDS의 BC7 블록을 그대로 보존한다는 의미는 아닙니다. DDS 입력은 픽셀로 디코딩된 뒤 새로운 BC7 블록으로 인코딩될 수 있으므로 원본과 비트 단위로 같다고 보장할 수 없습니다. 이 기능은 현재 압축률을 탐색하는 미리보기이며, 시각적 품질 검증과 런타임 통합 전에는 실제 게임 모드에 사용하지 마세요.

basisu는 XUBC7 출력 KTX2를 생성하며, 현재 일반 3DMigoto는 이 KTX2를 직접 로딩하지 않습니다. 미리보기 폴더에는 모드의 INI나 원본 리소스가 포함되지 않습니다.

Basis Universal 공식 자료:
- https://github.com/BinomialLLC/basis_universal
- https://github.com/BinomialLLC/basis_universal/wiki/XUBC7-Usage-Guide

## 명령줄 / JSON 보고서

~~~powershell
py -3.11 -m mod_optimizer "D:\Mods\MyMod"
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --json report.json
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --json report.json --no-hash
~~~

## 미참조 후보 복사본

GUI는 모드 폴더 안의 INI에서 정적 filename 참조를 찾지 못한 DDS/BUF/IB/VB 파일을 후보로 표시합니다. 이는 런타임에서 사용되지 않는다는 보장이 아닙니다. 동적 참조, 다른 INI, 외부 스크립트 또는 다른 로더에서 접근할 수 있습니다.

후보를 선택해 복사본을 만들더라도 원본을 수정하거나 삭제하지 않습니다. 분석 후 파일 목록이나 참조가 바뀌면 복사 작업을 거부합니다. 별도 복사본은 게임에서 직접 확인하세요.

## Windows 실행 파일 빌드

프로젝트 루트의 PowerShell에서 실행합니다.

~~~powershell
.\scripts\build_windows.ps1
~~~

성공하면 dist\3DMigotoModOptimizer.exe가 생성됩니다.

GitHub Actions의 Windows build workflow는 테스트를 실행하고, 수동 실행 또는 v* 태그에서 실행 파일을 빌드합니다. workflow를 Actions에서 사용하려면 PR 변경사항을 기본 브랜치에 병합해야 합니다.

## 현재 구현되지 않은 기능

- 압축된 KTX2를 기존 3DMigoto에 직접 공급하는 런타임
- BUF / IB의 Zstandard 압축 및 메모리 복원
- INI 자동 수정 / 패키지 파일 직접 참조
- 원본 BC7 블록을 비트 단위로 보존하는 XUBC7 변환 경로
- 실제 게임 실행 중의 호환성 테스트

개발 순서는 docs/ROADMAP.md를 참고하세요.
