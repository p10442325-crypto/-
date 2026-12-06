# 3DMigoto Mod Optimizer

3DMigoto / GIMI 모드 폴더를 **안전하게 분석하고, 검토한 미참조 후보를 제외한 별도 복사본을 만드는 Windows용 도구**입니다.

현재 버전은 원본 모드 폴더를 수정하거나 삭제하지 않습니다.

## 현재 기능 (v0.2.0)

- 모드 폴더 재귀 스캔
- INI의 정적 filename 참조 분석
- DDS / BUF / IB / VB 및 기타 확장자별 용량 집계
- DDS 헤더에서 해상도, 밉맵 수, DXGI / FourCC 포맷 읽기
- 동일 크기 파일의 SHA-256 완전 중복 확인
- GUI 및 JSON 보고서 출력
- GUI에서 사용자가 선택한 미참조 후보를 제외한 새 복사본 생성
- 복사 전에 파일 목록·크기·INI 참조를 다시 확인해 오래된 분석 결과 거부
- 원본 모드 폴더는 항상 보존

> **중요:** "INI 참조 없음"은 "게임 실행 중 사용하지 않음"과 동일하지 않습니다. 동적 리소스, 외부 INI, 다른 모드 로더 또는 스크립트에서 참조할 수 있습니다. 프로그램은 후보를 자동 삭제하지 않으며, 사용자가 직접 선택한 경우에도 원본은 그대로 둡니다. 새 복사본을 실제 게임에서 테스트하세요.

## 설치 및 실행

Python 3.10 이상이 필요합니다. Windows Python 설치에는 Tkinter가 포함된 배포판을 사용하세요.

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
~~~

### 명령줄 / JSON 보고서

~~~powershell
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter"
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter" --json report.json
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter" --json report.json --no-hash
~~~

## GUI 사용법

1. **폴더 선택**을 눌러 모드 폴더를 지정합니다.
2. **분석**을 누릅니다.
3. 결과 목록에서 "참조 없음(확인)"으로 표시된 DDS / BUF / IB / VB 파일을 확인합니다.
4. 제외할 후보만 Ctrl 또는 Shift로 선택합니다.
5. **선택한 미참조 후보 제외 복사본 만들기**를 누르고 원본 폴더 바깥의 저장 위치를 선택합니다.
6. 생성된 _cleaned 복사본을 별도의 모드로 설치해 게임에서 검증합니다.

복사본 생성은 기존 파일을 덮어쓰지 않습니다. 같은 이름의 결과 폴더가 이미 있으면 _2, _3 등의 새 이름을 사용합니다.

## Windows 실행 파일 만들기

PowerShell에서 프로젝트 폴더로 이동한 뒤 다음을 실행합니다.

~~~powershell
.\scripts\build_windows.ps1
~~~

성공하면 다음 파일이 만들어집니다.

~~~text
dist\3DMigotoModOptimizer.exe
~~~

GitHub Actions에서도 Windows 실행 파일을 빌드할 수 있습니다. 저장소의 **Actions → Windows build → Run workflow**를 사용하거나, v0.2.0 형식의 버전 태그를 푸시하면 테스트 후 실행 파일을 아티팩트로 업로드합니다. workflow가 기본 브랜치에 반영된 뒤 사용할 수 있습니다.

## 분석 상태 의미

- **참조됨:** 모드 폴더 안의 INI에서 정적 filename 참조를 찾았습니다.
- **참조 없음(확인):** INI 파일이 있고, DDS/BUF/IB/VB 파일의 정적 경로 참조를 찾지 못했습니다.
- **판정 보류:** INI가 없거나 현재 분석기가 참조를 해석하지 못했습니다.
- **중복:** 파일 바이트가 SHA-256 기준으로 완전히 동일한 파일이 하나 이상 더 있습니다.

경로 참조는 Windows 역슬래시 구분자와 대소문자 차이를 고려합니다. 모드 폴더 바깥을 가리키거나 변수로 동적으로 만들어지는 경로는 자동으로 해석하지 않습니다.

## 현재 하지 않는 작업

아직 다음 기능은 구현되지 않았습니다.

- DDS 텍스처의 XUBC7 / KTX2 변환
- XUBC7 압축 데이터를 3DMigoto에 직접 공급하는 런타임
- BUF / IB 파일의 Zstandard 압축 및 런타임 복원
- INI 자동 수정 또는 새로운 패키지 형식
- 셰이더, 텍스처 채널 또는 해상도 변경

이 기능들은 별도 개발과 실제 게임 검증이 필요합니다. 특히 압축 파일을 모드 폴더에 저장하면서 실행 시 디스크에 원본을 다시 풀지 않으려면, 사용하는 GIMI/XXMI 런타임의 리소스 로딩 경로를 확장해야 합니다.

## 개발 / 테스트

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m unittest discover -s tests -v
~~~

구현 단계와 기술 검증 항목은 [docs/ROADMAP.md](docs/ROADMAP.md)를 참고하세요.

## 설계 원칙

1. 원본 모드 파일은 덮어쓰거나 삭제하지 않습니다.
2. 정적 INI 참조 분석과 실제 런타임 참조를 혼동하지 않습니다.
3. 미참조 후보는 사용자가 확인한 경우에만 복사본에서 제외합니다.
4. 화질 손실이 있는 변환은 기본값으로 적용하지 않습니다.
5. 압축/복원 기능은 원본과의 검증 테스트를 통과한 뒤 추가합니다.
