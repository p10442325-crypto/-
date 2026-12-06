# XXMI Mod Optimizer (GIMI / SRMI / ZZMI)

Genshin Impact의 GIMI, Honkai: Star Rail의 SRMI, Zenless Zone Zero의 ZZMI처럼 **XXMI Launcher가 관리하는 3DMigoto 기반 모드**를 분석하고, DDS / BUF / IB / VB 리소스를 **무손실 Zstandard로 더 작게 저장하는 방법을 시험하는 Windows 도구**입니다.

방향은 게임별 DLL을 따로 만드는 것이 아니라 세 임포터가 공유하는 **XXMI 공통 라이브러리(XXMI-Libs-Package)**에 압축 해제 기능을 추가하는 것입니다. 게임별 임포터 설정과 모드 차이는 유지하며, 실제 호환성은 GIMI / SRMI / ZZMI 각각에서 확인해야 합니다.

XXMI-Libs-Package v1.4.4 공통 DLL 패치와 Windows 자동 빌드가 성공했습니다. 사용자 실환경 수동 스모크 테스트에서도 커스텀 DLL 적용, 게임 실행, 런타임 후보의 압축 리소스 표시가 정상으로 확인됐습니다.

## 대상 및 범위

- GIMI: Genshin Impact
- SRMI: Honkai: Star Rail
- ZZMI: Zenless Zone Zero
- 공통 런타임 기반: SpectrumQT/XXMI-Libs-Package

압축 후보 포맷은 DDS / BUF / IB / VB 네 종류입니다. 파일을 이미지나 메시 데이터로 다시 인코딩하지 않고 원본 바이트를 그대로 Zstandard로 압축합니다. 따라서 DDS의 DXGI/FourCC 포맷, 해상도, 밉맵과 BUF/IB/VB 데이터 바이트는 복원 시 동일합니다. INI의 정적 `filename =` 참조가 확인된 리소스만 런타임 후보로 압축하며, 동적 스크립트 참조는 자동 판별하지 못합니다.

## 현재 기능 (v0.5.0-alpha1)

- 모드 폴더 재귀 스캔
- INI의 정적 filename 참조 분석
- DDS / BUF / IB / VB 및 기타 확장자별 용량 집계
- DDS 해상도, 밉맵 수, DXGI / FourCC 포맷 확인
- SHA-256 기반 완전 중복 파일 확인
- Tkinter GUI, CLI, GUI/CLI 일괄 처리, JSON 분석 보고서
- 선택한 미참조 후보를 제외한 별도 복사본 생성 (원본 보존)
- DDS / BUF / IB / VB의 Zstandard 무손실 압축 미리보기
- 원본 바이트와 SHA-256 복원 검증
- 커스텀 XXMI 런타임용 폴더 후보 생성
- 압축 이득이 있는 정적 INI 참조 리소스만 .zst로 저장
- 압축한 파일을 가리키는 INI filename 경로만 자동으로 .zst를 추가
- 압축 이득이 없거나 정적 참조가 확인되지 않은 리소스는 원본 그대로 유지
- Windows PyInstaller 빌드 스크립트 및 GitHub Actions workflow

## 설치 및 실행

Python 3.10 이상이 필요합니다. GUI에는 Tkinter를 사용합니다.

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
~~~

## GUI 사용법

**Mods 폴더 전체 복사 최적화** 버튼을 사용하면 게임의 `Mods` 폴더만 한 번 선택하면 됩니다. 앱이 Windows의 `desktop.ini` 같은 메타데이터를 제외하고 하위 폴더를 최대 32단계까지 검색해 모드를 찾습니다. 그런 다음 원본 Mods 폴더 전체를 같은 상대 경로·폴더명·파일명으로 복사하고, 복사본에만 변경된 INI와 새 `.zst` 파일을 반영합니다. 결과는 원본 Mods 폴더의 상위에 생성되는 `XXMI_Optimized_날짜_시간/Mods`에 저장됩니다. **원본 Mods 폴더는 직접 수정하지 않습니다.**

모드 하나라도 처리에 실패하거나 취소되면 불완전한 복사본을 완성본으로 표시하지 않습니다. 이전 실험 버전이 원본 Mods의 INI를 `.zst`로 바꾸고 원본 리소스도 남긴 흔적(같은 이름의 원본 파일과 `.zst` 파일)이 감지되면, 잘못된 상태를 다시 복제하지 않도록 자동 처리를 중단합니다. 이 경우 백업한 원본 Mods로 먼저 복원해야 합니다. 복사본을 만들기 전에 원본 참조 파일을 검사하고, 복사본 안에서만 변경된 INI를 백업한 뒤 반영합니다. 원본 DDS / BUF / IB / VB 파일은 복사본에서도 자동 삭제하지 않습니다. 먼저 `XXMI_Optimized_.../Mods` 복사본을 커스텀 런타임으로 테스트하고, 정상 로드를 확인한 뒤에만 기존 Mods 폴더를 백업하고 교체하세요. 이 기능은 Zstandard를 지원하는 커스텀 XXMI 런타임이 준비된 경우에만 사용해야 합니다.

1. **폴더 선택**으로 모드 폴더를 지정합니다.
2. **분석**을 눌러 INI 참조와 리소스 정보를 확인합니다.
3. "참조 없음(확인)" 후보를 선택하면 원본을 건드리지 않고 별도 복사본에서 제외할 수 있습니다.
4. **Zstandard 무손실 압축 미리보기**는 모든 DDS / BUF / IB / VB를 대상으로 압축 가능 용량을 측정하는 별도 실험 폴더를 만듭니다. INI 정적 참조 리소스 절감률도 별도로 표시합니다.
5. **커스텀 XXMI 런타임 후보 만들기**는 INI에서 정적으로 참조된 리소스만 압축하고, 해당 INI 경로를 .zst에 맞게 바꾼 후보 폴더를 만듭니다.

모든 출력은 원본 모드 폴더 바깥의 새 폴더에 생성됩니다.

GUI의 **여러 모드 일괄 처리** 버튼으로 상위 폴더 검색, 분석/미리보기/런타임 작업 선택, 현재 모드와 파일 단위 진행 상황을 볼 수 있습니다.

- **런타임** 출력의 `Mods`는 기존 폴더를 대체하는 완성본이 아닙니다. 압축에 성공한 새 `.zst` 파일과 경로가 바뀐 INI만 원본과 같은 상대 경로로 담는 *변경분(overlay)* 입니다.
- 기존 **여러 모드 일괄 처리**에서 만든 델타 오버레이는 GUI의 **수동 변경분 적용** 버튼으로 별도 적용할 수 있습니다. 이 수동 기능은 기존 Mods 폴더에 변경 파일만 병합합니다. 자동 최적화 기능은 이 방식으로 원본을 수정하지 않고 전체 복사본을 만듭니다.
- 덮어쓰기 대상은 결과 폴더 안의 별도 백업 폴더에 복사하고, 설치 후 SHA-256을 확인합니다. 설치 중 실패하면 이미 복사한 파일을 백업으로 복구합니다. 전체 `Mods` 폴더를 대체하지 않으며 원본 DDS/BUF/IB/VB도 자동 삭제하지 않습니다.
- 원본 리소스를 정리하려면 `remove-originals-after-testing.txt`에 나온 파일을 커스텀 런타임으로 인게임 로딩을 확인한 뒤에만 직접 삭제하세요.
- **미리보기**는 비교 측정 전용이며 `Preview` 폴더에 저장됩니다. `assets` / `metadata`로 나뉘는 비설치용 결과이므로 게임 Mods에 복사하면 안 됩니다.

기본 사용자는 위의 **Mods 폴더 전체 복사 최적화**만 사용하면 됩니다. 나머지 버튼은 개별 모드 분석이나 기존 델타 배치 작업을 위한 고급 기능입니다.

진행 중에는 파일 경로와 파일 수를 표시합니다. 대용량 파일을 압축하고 복원 검증하는 동안 같은 파일명이 잠시 유지될 수 있으며, **배치 중지**는 현재 모드 작업을 마친 뒤 다음 모드부터 중단합니다. 원본 모드 폴더는 변경하지 않습니다.

## 여러 모드 일괄 처리 (CLI)

여러 모드를 한 번에 분석하거나 각각의 압축 결과를 만들 수 있습니다. 각 모드는 독립적으로 처리되며 서로 합쳐지지 않습니다. 한 모드에서 오류가 나도 나머지 모드는 계속 처리합니다. 출력 경로는 **아직 존재하지 않는 새 폴더**여야 합니다.

부모 폴더 아래에서 INI가 있는 모드 폴더를 자동 검색해 일괄 분석합니다.

~~~powershell
py -3.11 -m mod_optimizer --batch-parent "D:\Mods" --batch-depth 2 --batch-action analyze --batch-output "D:\Reports\Mods_Analysis"
~~~

같은 방식으로 무손실 미리보기 또는 커스텀 런타임 후보를 만들 수 있습니다.

~~~powershell
py -3.11 -m mod_optimizer --batch-parent "D:\Mods" --batch-depth 2 --batch-action preview --batch-output "D:\Output\Mods_Preview" --zstd-level 19
py -3.11 -m mod_optimizer --batch-parent "D:\Mods" --batch-depth 2 --batch-action runtime --batch-output "D:\Output\Mods_Runtime" --zstd-level 19
~~~

검색 대신 처리할 폴더를 직접 여러 번 지정할 수도 있습니다.

~~~powershell
py -3.11 -m mod_optimizer --batch-folder "D:\Mods\ModA" --batch-folder "D:\Mods\ModB" --batch-action runtime --batch-output "D:\Output\Batch_Runtime"
~~~

완료 후 `batch-report.json`과 Excel에서 열기 쉬운 UTF-8 BOM `batch-report.csv`가 생성됩니다. 런타임 배치의 `Mods` 폴더에는 변경된 INI와 `.zst` 파일만 들어가는 델타 오버레이가 생성됩니다. GUI의 안전 설치 기능은 정적으로 참조되는 미압축 파일(예: PNG)이 기존 대상에 남아 있는지 먼저 확인하고, 변경 파일만 백업과 함께 병합합니다. 이 검사 없이 수동으로 전체 폴더를 대체하지 마세요. 원본 리소스 삭제 후보는 `remove-originals-after-testing.txt`에 별도로 기록됩니다. 미리보기 배치는 `Preview`에 생성되며 설치용이 아닙니다. 일부 실패가 있으면 CLI 종료 코드는 1이 됩니다.

런타임 배치 결과도 일반 XXMI에서 바로 설치할 수 있는 폴더가 아닙니다. 호환되는 커스텀 런타임이 필요하며, 원본 모드 폴더는 변경하지 않습니다.

## 커스텀 XXMI 런타임 후보 만들기

GUI 버튼을 누르거나 명령줄에서 실행합니다.

~~~powershell
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --runtime-candidate --output "D:\Temp\MyMod_runtime_candidate" --zstd-level 19
~~~

이 모드는 다음과 같이 동작합니다.

- INI에서 정적으로 참조되는 DDS / BUF / IB / VB만 압축 대상으로 삼습니다.
- Zstandard로 압축한 파일이 원본보다 작을 때만 .zst 파일로 저장합니다.
- 압축한 파일은 다시 복원하고 원본 SHA-256과 바이트 단위로 비교합니다.
- 복원 검증을 통과한 파일만 해당 INI filename 경로에 .zst를 추가합니다.
- 압축해도 작아지지 않는 파일은 원본 이름과 바이트를 그대로 복사합니다.
- 정적 INI 참조가 확인되지 않는 파일도 안전을 위해 원본 상태로 둡니다.
- DDS / BUF / IB / VB의 파일 바이트는 손실 없이 보존되며, 이미지 재인코딩이나 메시 포맷 변환은 하지 않습니다.
- 원본 모드와 INI는 수정하지 않습니다.

결과 폴더에는 runtime-manifest.json과 REQUIRES_CUSTOM_XXMI_RUNTIME.txt가 생성됩니다. manifest에는 `runtime_family: XXMI`, `runtime_source_version: v1.4.4`, 그리고 의도한 대상 임포터 `GIMI / SRMI / ZZMI`가 기록됩니다. `importer_compatibility_verified`는 실제 게임 테스트를 통과한 임포터만 추가하며, 현재는 빈 목록입니다.

이 후보에는 필요한 런타임의 upstream commit, 패치 버전, x64 / Release 계약도 기록됩니다. 런타임 DLL 빌드 아티팩트의 `runtime-build-manifest.json`과 대조하려면, DLL 아티팩트를 압축 해제한 뒤 다음 검사를 실행하세요.

~~~powershell
py -3.11 scripts/verify_xxmi_runtime.py "D:\Output\MyMod_runtime_candidate" "D:\Temp\XXMI-Zstandard-DLL-Release-x64"
~~~

검사는 DLL SHA-256과 upstream commit·패치 버전·아키텍처·빌드 구성이 모두 일치해야 통과합니다. 이는 파일 검증만 수행하며 DLL을 설치하거나 교체하지 않습니다.

### DLL 업데이트 원칙

XXMI Launcher 앱 자체의 업데이트만으로 커스텀 DLL을 바꿀 필요는 없습니다. DLL을 빌드하는 공통 런타임 소스(XXMI-Libs-Package)가 바뀌면 변경 내용을 먼저 검토하고, 로더/API/ABI 등에 영향이 있을 때만 패치 재적용·빌드·회귀 테스트를 합니다. Launcher 복구나 패키지 재배포는 공식 DLL을 다시 설치할 수 있으므로, 이때만 실제 DLL의 SHA-256이 바뀌었는지 확인하면 됩니다. 즉, XXMI가 업데이트될 때마다 DLL을 교체하는 방식이 아닙니다.


### 현재 DLL이 업데이트/복구로 바뀌었는지 확인

XXMI Launcher 업데이트나 복구가 실제 DLL을 다시 배포했는지 확인하고 싶을 때만, 사용자가 직접 선택한 DLL 경로를 검사합니다. 처음 정상 동작을 확인한 DLL의 기준 해시를 별도 JSON 파일로 저장합니다.

~~~powershell
py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\선택한_인스턴스\d3d11.dll" --save-baseline "D:\RuntimeSnapshots\xxmi-known-good.json"
~~~

나중에 같은 파일을 다시 검사합니다.

~~~powershell
py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\선택한_인스턴스\d3d11.dll" --baseline "D:\RuntimeSnapshots\xxmi-known-good.json"
~~~

빌드 아티팩트의 manifest도 함께 지정하면 해당 빌드의 파일명과 SHA-256까지 대조합니다.

~~~powershell
py -3.11 scripts/inspect_xxmi_runtime.py "D:\XXMI\선택한_인스턴스\d3d11.dll" --manifest "D:\Temp\XXMI-Zstandard-DLL-Release-x64\runtime-build-manifest.json"
~~~

기준 해시와 달라졌다는 결과는 파일 바이트가 바뀌었다는 뜻일 뿐, 그 자체로 업데이트가 필요하거나 DLL이 호환되지 않는다는 뜻은 아닙니다. Launcher가 공식 DLL을 재배포했는지 먼저 확인하고, 필요한 경우에만 패치 런타임을 다시 빌드·검증합니다. 기준 JSON은 사용자가 지정한 별도 위치에만 저장하며 기존 파일은 덮어쓰지 않습니다. 검사 도구는 설치 폴더를 자동 검색하지 않고 DLL을 설치·교체·수정하지 않습니다.

### XXMI upstream 업데이트 확인

현재 고정된 upstream 커밋과 저장소 기본 브랜치의 최신 커밋이 다른지 주간 자동 점검합니다. 직접 확인하려면 다음을 실행합니다.

~~~powershell
py -3.11 scripts/check_xxmi_upstream.py
~~~

업데이트가 발견되어도 원본 코드를 자동으로 가져오거나 패치·DLL을 교체하지 않습니다. 새 upstream 커밋은 패치 위치와 빌드 결과를 검토한 뒤 별도 작업으로 반영해야 합니다.



<badge color="warning">아직 게임에 설치하면 안 됩니다</badge>

기본 XXMI / 3DMigoto DLL은 .zst 리소스를 읽지 못합니다. 이 후보 폴더는 전용 DLL 패치가 적용된 런타임에서만 사용할 수 있습니다. 아래 연동 문서의 패치를 빌드하고 게임에서 확인하기 전까지는 설치하지 마세요.

## 미리보기와 런타임 후보의 절감률 비교

두 버튼의 **전체 폴더 절감률**은 서로 다른 파일 처리 정책을 반영하므로 서로 같을 필요가 없습니다.

- **미리보기 전체 폴더 절감률**: INI 참조 여부와 관계없이 DDS / BUF / IB / VB 전부를 압축 시도합니다. 따라서 정적 INI 미참조 리소스의 압축 이득도 포함합니다.
- **런타임 후보 전체 폴더 절감률**: INI에서 정적으로 참조된 DDS / BUF / IB / VB만 압축합니다. 미참조 리소스는 안전을 위해 원본 그대로 보존합니다.
- **직접 비교할 지표**: 미리보기의 `static_ini_referenced_asset_saved_percent`와 런타임 manifest의 `static_ini_referenced_payload_saved_percent`입니다. 같은 원본 폴더와 압축 레벨이라면 같은 값이 나와야 합니다.

두 전체 폴더 절감률은 원본 모드 폴더 전체 크기를 기준으로 계산하며, 각 출력의 manifest·안내 파일도 출력 크기에 포함합니다. 따라서 미리보기의 전체 절감률이 런타임 후보보다 높게 나오는 것은 미참조 리소스까지 압축하는 정책 차이 때문에 정상입니다. 반대로 두 기능의 정적 INI 참조 리소스 절감률이 서로 다르면, 그때는 원본 폴더·압축 레벨·512 MiB 제한 처리·manifest의 바이트 수를 비교해 원인을 조사해야 합니다.

GUI에서도 **전체 폴더 절감률**과 **정적 INI 참조 리소스 절감률(직접 비교 지표)**을 구분해서 표시합니다.

## Zstandard 무손실 압축 미리보기

GUI 또는 명령줄에서 실행할 수 있습니다.

~~~powershell
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --zstd-preview --output "D:\Temp\MyMod_zstd_preview" --zstd-level 19
~~~

이 출력은 리소스가 Zstandard로 얼마나 줄어드는지만 측정합니다. INI는 원래 경로를 그대로 유지하며, 결과 폴더는 기본 XXMI DLL에서 쓸 수 없습니다.

## 샘플 모드 측정

업로드된 HuohuoCafeOuting ~ Aotanist 모드의 DDS/BUF/IB 데이터 60,453,700바이트를 시스템 Zstandard 1.5.7, 레벨 19로 별도 측정했을 때 9,037,145바이트로 줄었습니다. 리소스 데이터만 기준으로 약 85% 감소한 실험값입니다. INI/JPG/JSON 등 기타 파일과 manifest가 추가되므로 최종 폴더의 절감률은 이 수치와 다릅니다. 이 결과는 실제 게임 로더에서 측정한 것이 아니라 독립적인 압축 및 복원 실험입니다.

## XXMI 공통 런타임 연동 상태

XXMI Launcher는 GIMI / SRMI / ZZMI를 게임별 Model Importer로 관리하고, XXMI-Libs-Package는 공통 XXMI DLL 계층을 제공합니다. 이 프로젝트는 게임별 임포터를 교체하지 않고 공통 DLL의 리소스 읽기 경로에 Zstandard 복원을 추가하는 설계입니다.

현재 확인한 공통 XXMI 소스에서는 다음 위치가 리소스 로딩과 직접 연결됩니다.

- CommandList.cpp의 CustomResource::LoadBufferFromFile()
- CommandList.cpp의 CustomResource::LoadFromFile()
- DirectXTK의 CreateDDSTextureFromMemoryEx()

따라서 전용 런타임은 .buf.zst / .ib.zst를 메모리에서 풀어 기존 버퍼 생성 경로에 전달하고, .dds.zst는 메모리에서 원래 DDS 바이트로 복원한 뒤 DirectXTK 메모리 로더에 전달하도록 설계합니다.

C++ 패치 스크립트는 scripts/apply_xxmi_zstd_patch.ps1에 있으며, .github/workflows/xxmi-runtime-build.yml이 Windows에서 원본 소스를 패치하고 Release x64 DLL을 빌드합니다. 빌드 성공과 실제 게임 테스트 결과는 구분해서 확인해야 합니다. 자세한 내용은 [docs/XXMI_RUNTIME_INTEGRATION.md](docs/XXMI_RUNTIME_INTEGRATION.md)를 참고하세요.

기준 upstream: https://github.com/SpectrumQT/XXMI-Libs-Package, v1.4.4 커밋 78849a075731366c6e302353adff16bfcf23cf74. XXMI Launcher의 `MigotoPackage`는 실행 전 공식 패키지 DLL을 배포하고 서명을 확인합니다. 로컬에서 수정한 DLL은 공식 서명과 일치하지 않으므로 일반 설정에서는 공식 DLL로 복구될 수 있습니다. 런처의 `unsafe_mode` 동작과 테스트용 별도 프로필에 대해서는 [런타임 연동 문서](docs/XXMI_RUNTIME_INTEGRATION.md)의 배포 주의사항을 확인하세요. 사용자 실환경 수동 스모크 테스트에서는 커스텀 DLL과 런타임 후보 리소스가 정상 동작했습니다. 다만 XXMI Launcher 업데이트/복구가 사용자 DLL을 교체하거나 무결성 검사를 거부하는지, 그리고 게임별 설치본·임포터 버전별 차이가 있는지는 별도로 기록해야 합니다. upstream은 GPL-3.0이므로 수정 DLL을 배포할 때 해당 라이선스 조건을 따라야 합니다.

## 미참조 후보 복사본

GUI는 모드 폴더 안의 INI에서 정적 filename 참조를 찾지 못한 DDS/BUF/IB/VB 파일을 후보로 표시합니다. 이것은 런타임에서 사용되지 않는다는 보장이 아닙니다. 동적 참조, 다른 INI, 외부 스크립트 또는 다른 로더에서 접근할 수 있습니다.

후보를 선택해 복사본을 만들더라도 원본을 수정하거나 삭제하지 않습니다. 새 복사본은 게임에서 직접 확인하세요.

## Windows 실행 파일 빌드

프로젝트 루트의 PowerShell에서 실행합니다.

~~~powershell
.\scripts\build_windows.ps1
~~~

성공하면 dist\XXMIModOptimizer.exe가 생성됩니다.

GitHub Actions의 Windows build workflow는 PR에서도 테스트와 실행 파일 빌드를 수행합니다. 현재 실행 파일 이름은 `XXMIModOptimizer.exe`이며, 실행 파일 아티팩트는 30일 동안 보관됩니다.

## 추가 검증 항목

- GIMI / SRMI / ZZMI별 임포터·Launcher 버전과 실제 테스트 조합 기록
- DDS / BUF / IB / VB 각 리소스 유형 및 다양한 모드 샘플의 회귀 테스트
- XXMI Launcher 업데이트/복구 후 커스텀 DLL 유지 및 복구 절차 확인
- BC7 DDS 등 다양한 텍스처의 화면 품질·밉맵·색 공간 비교
- 로딩 시간과 메모리 사용량 측정

개발 순서는 docs/ROADMAP.md를 참고하세요.
