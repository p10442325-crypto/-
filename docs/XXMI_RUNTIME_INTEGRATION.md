# XXMI / 3DMigoto 런타임 연동 설계

이 문서는 runtime-candidate 폴더를 실제로 읽을 수 있도록 XXMI 3DMigoto DLL에 추가해야 하는 작업을 정리합니다.

## 기준 소스

분석 기준은 2026-12-06에 확인한 다음 upstream입니다.

- 저장소: https://github.com/Weroxig/XXMI-Libs-Package
- 기준 커밋: 0972ea796236f07523846c1444d34903c19c1591
- 리소스 로딩 코드: https://github.com/Weroxig/XXMI-Libs-Package/blob/0972ea796236f07523846c1444d34903c19c1591/DirectX11/CommandList.cpp#L4263-L4351
- CustomResource 선언: https://github.com/Weroxig/XXMI-Libs-Package/blob/0972ea796236f07523846c1444d34903c19c1591/DirectX11/CommandList.h#L475-L550
- DDS 메모리 로더: https://github.com/Weroxig/XXMI-Libs-Package/blob/0972ea796236f07523846c1444d34903c19c1591/DirectXTK/Inc/DDSTextureLoader.h
- upstream 라이선스는 GPL-3.0입니다. 수정 DLL을 배포할 때는 upstream의 GPL 조건과 저작권 고지를 따라야 합니다. 이 저장소에는 upstream 소스 파일을 복사하지 않았습니다.

## 현재 로딩 경로에서 확인한 부분

upstream의 CustomResource::Substantiate()는 리소스를 처음 사용할 때만 파일 로딩을 수행합니다.

- 버퍼 타입(Buffer, StructuredBuffer, ByteAddressBuffer)은 LoadBufferFromFile()로 이동합니다.
- 텍스처는 LoadFromFile()에서 확장자를 보고 DDS 또는 WIC 로더를 선택합니다.
- 버퍼는 파일을 메모리로 읽은 뒤 SubstantiateBuffer()에 전달합니다.
- DDS는 현재 CreateDDSTextureFromFileEx()를 호출합니다.
- DirectXTK에는 파일 경로가 아닌 메모리 바이트를 받는 CreateDDSTextureFromMemoryEx()도 이미 있습니다.

따라서 전체 렌더러나 셰이더를 다시 만들 필요는 없습니다. 리소스가 처음 생성될 때 .zst를 메모리에서 풀고, 기존 버퍼/텍스처 생성 함수에 평소와 같은 원본 바이트를 전달하는 것이 목표입니다.

## 패키저가 생성하는 경로

예를 들어 원본 모드가 다음과 같다면:

~~~text
Mod/
  Mod.ini
  Body.buf
  Textures/Diffuse.dds
  Textures/Unused.dds
~~~

참조되는 파일 중 압축 이득이 있는 것만 .zst로 바뀝니다.

~~~text
Mod_runtime_candidate/
  Mod.ini                       # filename 경로 일부에 .zst 추가
  Body.buf.zst
  Textures/Diffuse.dds.zst
  Textures/Unused.dds           # 미참조라 그대로 보존
  runtime-manifest.json
  REQUIRES_CUSTOM_XXMI_RUNTIME.txt
~~~

Mod.ini의 파일명 변경은 해당 파일이 실제로 더 작아지고 SHA-256 복원 검증에 성공한 경우에만 수행합니다. 압축 이득이 없거나 정적 참조가 확인되지 않은 리소스는 기존 파일명과 바이트를 유지합니다.

## DLL에서 필요한 변경

### 1. Zstandard 라이브러리 추가

XXMI DLL의 Windows C++ 프로젝트에 Zstandard 헤더와 라이브러리를 연결합니다. 공식 프로젝트와 배포 방법은 https://github.com/facebook/zstd 를 기준으로 합니다.

런타임은 아래 절차를 사용해야 합니다.

1. .zst 파일을 읽습니다.
2. ZSTD_getFrameContentSize()로 복원 크기를 가져옵니다.
3. ZSTD_CONTENTSIZE_ERROR 또는 ZSTD_CONTENTSIZE_UNKNOWN이면 거부합니다.
4. 복원 크기가 SIZE_MAX, 설정한 메모리 제한, 버퍼의 DWORD 한계를 넘으면 거부합니다.
5. 메모리를 할당하고 ZSTD_decompress()를 호출합니다.
6. ZSTD_isError()와 실제 복원 바이트 수를 검사합니다.
7. 실패하면 GPU 리소스를 만들지 않고 원래의 로딩 오류 경로로 돌아갑니다.

패키저는 프레임에 체크섬과 원래 크기를 기록하므로 런타임이 별도 파일이나 디스크 임시 추출에 의존하지 않아도 됩니다.

### 2. 버퍼 로딩 수정 지점

DirectX11/CommandList.cpp의 CustomResource::LoadBufferFromFile()에서 현재 CreateFile / ReadFile로 읽는 부분에 .zst 경로를 처리하는 분기를 추가합니다.

- 일반 .buf / .ib: 현재 경로 그대로 유지
- .buf.zst / .ib.zst: 메모리에서 Zstandard 복원
- 복원한 포인터와 크기를 기존 SubstantiateBuffer()에 전달
- 기존 함수가 입력 버퍼를 realloc할 수 있으므로 vector::data()를 직접 넘기지 말고, malloc 계열로 할당한 소유권 있는 버퍼를 전달하고 기존과 같이 해제합니다.
- ByteWidth는 DWORD 범위 안인지 확인합니다.

### 3. DDS 텍스처 로딩 수정 지점

CustomResource::LoadFromFile()에서 텍스처 확장자를 구분하는 부분을 확장합니다.

- .dds: 현재 CreateDDSTextureFromFileEx() 경로 유지
- .dds.zst: 메모리에서 Zstandard를 복원한 뒤 CreateDDSTextureFromMemoryEx() 호출
- 그 외 이미지: 현재 WIC 경로 유지

DDS 바이트 자체는 재인코딩하지 않습니다. 압축을 풀면 원래 DDS 파일 바이트가 그대로 나오므로 BC7/BC5 포맷, 색 공간, 밉맵 데이터는 원본과 동일해야 합니다. GPU에는 기존과 같은 DXGI 포맷의 리소스가 생성됩니다.

### 4. 캐싱과 오류 처리

Substantiate()가 리소스를 처음 사용할 때 한 번만 로드하므로, 압축 해제도 같은 시점에 한 번만 수행합니다. 매 프레임이나 매 draw call에서 해제하면 안 됩니다.

- 생성된 D3D 리소스는 기존 CustomResource 수명/캐시 경로를 따릅니다.
- 압축 데이터 임시 버퍼는 Create* 호출 후 바로 해제합니다.
- 잘못된 프레임, 크기 불일치, 체크섬 실패, 메모리 부족은 로그에 남기고 리소스 생성에 실패시킵니다.
- .zst가 아닌 파일의 기존 동작은 변경하지 않습니다.

## 검증 순서

1. 먼저 .buf.zst 한 개만 테스트합니다.
2. 메모리 복원 결과의 바이트 수와 SHA-256을 패키저 manifest와 비교합니다.
3. 다음으로 작은 BC7 DDS 한 개를 .dds.zst로 로드합니다.
4. 원본 DDS와 압축 경로가 만든 GPU 텍스처의 DXGI 포맷, 크기, 밉맵 수를 비교합니다.
5. 그 다음 샘플 캐릭터 모드의 모든 리소스를 적용합니다.
6. 마지막으로 기존 .dds / .buf / .ib 파일만 있는 모드도 그대로 작동하는지 확인합니다.

## 현재 상태

이 저장소에는 패키저와 이 연동 설계가 들어 있습니다. XXMI DLL 자체는 아직 수정하거나 빌드하지 않았습니다. 그러므로 _runtime_candidate 폴더는 실험용이며, 전용 런타임 패치가 완성되기 전에는 게임에 설치하면 안 됩니다.
