# 3DMigoto Mod Optimizer

3DMigoto / GIMI 모드 폴더를 안전하게 분석하고, 실제 리소스 데이터의 **무손실 압축률을 시험하는 Windows 도구**입니다.

현재 버전은 원본 파일을 수정하지 않는 분석·미리보기 단계입니다. 압축 출력은 일반 3DMigoto에서 직접 사용할 수 없으며, 게임에 설치 가능한 압축 모드를 만들려면 별도의 런타임 통합이 필요합니다.

## 현재 기능 (v0.3.0-alpha2)

- 모드 폴더 재귀 스캔
- INI의 정적 filename 참조 분석
- DDS / BUF / IB / VB 및 기타 확장자별 용량 집계
- DDS 헤더에서 해상도, 밉맵 수, DXGI / FourCC 포맷 확인
- SHA-256 기반 완전 중복 파일 확인
- Tkinter GUI, CLI, JSON 분석 보고서
- 사용자가 선택한 미참조 후보를 제외한 별도 복사본 생성 (원본 보존)
- DDS / BUF / IB / VB를 Zstandard로 무손실 압축하는 별도 미리보기 패키지 생성
- 압축 출력의 SHA-256 복원 검증
- 압축이 원본보다 커지는 파일은 원본 바이트 그대로 저장
- Windows PyInstaller 빌드 스크립트 및 GitHub Actions workflow

## 설치 및 실행

Python 3.10 이상이 필요합니다. GUI에는 Tkinter를 사용합니다.

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
~~~

## GUI 사용법

1. **폴더 선택**으로 모드 폴더를 지정합니다.
2. **분석**을 눌러 INI 참조와 리소스 정보를 확인합니다.
3. "참조 없음(확인)" 후보를 선택하면 별도 복사본에서만 제외할 수 있습니다.
4. **Zstandard 무손실 압축 미리보기**를 누르면 원본 폴더 바깥에 압축 결과를 만듭니다.
5. 결과 폴더의 manifest.json에서 파일별 원본 크기, 저장 크기, SHA-256을 확인할 수 있습니다.

모든 출력은 원본 모드 폴더 바깥의 새 폴더에 생성됩니다.

## Zstandard 무손실 압축 미리보기

GUI 또는 명령줄에서 실행할 수 있습니다.

~~~powershell
py -3.11 -m mod_optimizer "D:\Mods\MyMod" --zstd-preview --output "D:\Temp\MyMod_zstd_preview" --zstd-level 19
~~~

처리 방식:

- DDS / BUF / IB / VB 파일을 Zstandard로 압축합니다.
- 압축 결과를 다시 스트림으로 풀어 원본 SHA-256과 바이트 수가 일치하는지 검증합니다.
- 압축 파일이 원본보다 작을 때만 .zst로 저장합니다.
- 압축 파일이 더 크거나 이득이 없으면 원본 바이트를 그대로 복사합니다.
- INI, JSON, 미리보기 이미지 등 나머지 파일은 metadata/ 아래에 원본 그대로 복사합니다.
- 원본 폴더는 변경하지 않습니다.

압축 결과는 assets/, 원본 설정·메타데이터는 metadata/ 아래에 놓이며, manifest.json이 원본 경로와 저장 경로를 연결합니다.

**중요:** 이 폴더는 압축률 측정용 자산 패키지이며 설치 가능한 모드가 아닙니다. 기본 3DMigoto는 .zst 파일을 직접 읽지 않습니다. 런타임 로더가 구현되기 전에는 이 결과 폴더를 게임 모드 폴더에 넣지 마세요.

## 미참조 후보 복사본

GUI는 모드 폴더 안의 INI에서 정적 filename 참조를 찾지 못한 DDS/BUF/IB/VB 파일을 후보로 표시합니다. 이는 런타임에서 사용되지 않는다는 보장이 아닙니다. 동적 참조, 다른 INI, 외부 스크립트 또는 다른 로더에서 접근할 수 있습니다.

후보를 선택해 복사본을 만들더라도 원본을 수정하거나 삭제하지 않습니다. 분석 후 파일 목록이나 참조가 바뀌면 복사 작업을 거부합니다. 별도 복사본은 게임에서 직접 확인하세요.

## 압축률 측정 참고

업로드된 HuohuoCafeOuting ~ Aotanist.zip의 리소스 파일(DDS/BUF/IB) 60,453,700바이트를 시스템 Zstandard 1.5.7, 레벨 19로 독립 측정한 결과 9,037,145바이트로 압축됐습니다. 즉 리소스 데이터만 보면 약 85.0% 감소한 실험값입니다. INI와 미리보기 이미지 등 679,321바이트의 메타데이터는 별도이며, 패키지 manifest와 안내 파일 크기도 추가됩니다. 이 측정은 실제 Windows 앱이나 게임 로더에서 실행한 결과는 아니고, 실제 프로그램 결과는 설치된 Zstandard 버전에 따라 달라질 수 있습니다.

이는 파일 바이트를 무손실 압축할 수 있다는 뜻이지, 기본 3DMigoto가 압축 파일을 사용할 수 있다는 뜻은 아닙니다.

## Windows 실행 파일 빌드

프로젝트 루트의 PowerShell에서 실행합니다.

~~~powershell
.\scripts\build_windows.ps1
~~~

성공하면 dist\3DMigotoModOptimizer.exe가 생성됩니다.

GitHub Actions의 Windows build workflow는 테스트를 실행하고, 수동 실행 또는 v* 태그에서 실행 파일을 빌드합니다.

## 현재 구현되지 않은 기능

- .zst 자산을 기존 3DMigoto에 직접 공급하는 런타임
- 압축 자산을 디스크에 풀지 않고 메모리에서 Direct3D 리소스로 복원
- INI가 원본 파일 대신 manifest의 저장 경로를 참조하는 패키지 형식
- 실제 게임 실행 중의 호환성 테스트
- 기존 BC7 DDS 블록을 그대로 보존하는 XUBC7 슈퍼컴프레션 경로

XUBC7은 후속 연구 항목입니다. Basis Universal v2.5의 공식 설명에 따르면 DDS 인코더 입력은 지원되는 비압축 DDS 형식으로 제한되며, 기존 BC7 압축 DDS를 그대로 encoder 입력으로 전달하는 방식은 이 모드 파일에 바로 적용할 수 없습니다. BC7 DDS를 먼저 픽셀로 디코딩한 후 재인코딩하면 원본 BC7 블록이 달라질 수 있습니다.

개발 순서는 docs/ROADMAP.md를 참고하세요.
