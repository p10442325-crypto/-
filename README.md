# 3DMigoto Mod Optimizer

3DMigoto / GIMI 모드 폴더를 **안전하게 분석하는 Windows용 도구의 초기 버전**입니다.

현재 버전은 파일을 삭제하거나 수정하지 않습니다. 먼저 INI의 정적 **filename =** 참조를 읽고, DDS·BUF·IB 파일의 용량과 미참조 후보, 동일 파일 후보를 보고합니다.

## 현재 기능 (v0.1)

- 모드 폴더 재귀 스캔
- INI의 filename 경로 참조 분석
- DDS / BUF / IB / VB 및 기타 확장자별 용량 집계
- INI에서 참조되지 않는 리소스 후보 표시
- 파일 크기가 같은 항목에 한해 SHA-256으로 완전 중복 확인
- DDS 헤더에서 해상도, 밉맵 수, DXGI / FourCC 포맷 읽기
- GUI 및 JSON 보고서 출력

> **안전:** "INI 참조 없음"은 자동 삭제 판정이 아닙니다. 동적 리소스, JSON/외부 스크립트, 다른 로더의 참조는 현재 분석 대상이 아닐 수 있습니다. 후보를 직접 확인하고 원본 백업 후 테스트해야 합니다.

## 설치 및 실행

Python 3.10 이상이 필요합니다. GUI에는 Python에 포함된 Tkinter를 사용합니다.

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m mod_optimizer
~~~

설치 후에는 다음 명령으로도 GUI를 실행할 수 있습니다.

~~~powershell
mod-optimizer
~~~

### 명령줄 / JSON 보고서

~~~powershell
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter"
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter" --json report.json
py -3.11 -m mod_optimizer "D:\Games\Mods\MyCharacter" --json report.json --no-hash
~~~

## 분석 상태 의미

- **참조됨:** 모드 폴더 안의 INI에서 정적 filename 경로 참조를 찾았습니다.
- **참조 없음(확인 필요):** INI 파일이 있고, DDS/BUF/IB/VB 파일의 경로 참조를 찾지 못했습니다.
- **판정 보류:** INI가 없거나 현재 분석기가 참조를 해석하지 못했습니다.
- **중복:** 파일 바이트가 SHA-256 기준으로 완전히 동일한 파일이 하나 이상 더 있습니다.

경로 참조는 Windows의 역슬래시 구분자와 대소문자 차이를 고려합니다. 모드 폴더 바깥을 가리키는 경로는 분석 대상에서 제외합니다.

## 현재 하지 않는 작업

이 버전은 아직 다음 기능을 수행하지 않습니다.

- DDS 텍스처 변환 또는 재압축
- XUBC7 / KTX2 생성 및 런타임 디코딩
- BUF / IB 압축
- INI 자동 수정
- 파일 삭제 또는 모드 재패키징
- 3DMigoto DLL / C++ 런타임 수정

이 기능들은 분석 결과와 실제 모드 호환성을 먼저 검증한 뒤 별도 단계로 추가할 예정입니다. 특히 새 압축 형식을 모드 폴더에 저장하고 게임에서 직접 읽으려면, 기존 3DMigoto가 해당 형식을 읽도록 런타임 확장이 필요합니다.

## 개발 / 테스트

~~~powershell
py -3.11 -m pip install -e .
py -3.11 -m unittest discover -s tests -v
~~~

## 설계 원칙

1. 원본 모드 파일을 덮어쓰지 않습니다.
2. 정적 INI 참조 분석과 실제 런타임 참조를 혼동하지 않습니다.
3. 화질 손실이 있는 변환은 기본값으로 적용하지 않습니다.
4. 압축/복원 기능은 원본과의 검증 테스트를 통과한 뒤 추가합니다.
