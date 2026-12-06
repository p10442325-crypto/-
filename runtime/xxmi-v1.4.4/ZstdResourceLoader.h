// SPDX-License-Identifier: GPL-3.0-only
// Zstandard resource reader for the XXMI / 3DMigoto runtime patch.
// Copyright (C) 2026 3DMigoto Mod Optimizer contributors

#pragma once

#include <windows.h>
#include <zstd.h>

#include <algorithm>
#include <cstdint>
#include <cwchar>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

namespace ZstdResourceLoader
{
    constexpr unsigned long long kMaxResourceBytes = 512ULL * 1024ULL * 1024ULL;
    constexpr DWORD kReadChunkBytes = 1024U * 1024U;

    inline bool EndsWithI(const std::wstring& value, const wchar_t* suffix)
    {
        if (suffix == nullptr)
            return false;

        const size_t suffixLength = std::wcslen(suffix);
        if (value.size() < suffixLength)
            return false;

        return _wcsicmp(value.c_str() + (value.size() - suffixLength), suffix) == 0;
    }

    // Reads one complete Zstandard frame. Unknown-size frames, concatenated
    // frames, trailing bytes, and resources larger than the safety cap fail.
    // ZSTD_decompress also checks the frame checksum before returning.
    inline bool ReadAndDecompressFile(
        const std::wstring& path,
        std::vector<std::uint8_t>& output,
        std::wstring& error)
    {
        output.clear();
        error.clear();

        HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ,
            nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            error = L"Could not open the compressed resource";
            return false;
        }

        LARGE_INTEGER fileSize = {};
        if (!GetFileSizeEx(file, &fileSize) ||
            fileSize.QuadPart <= 0 ||
            static_cast<unsigned long long>(fileSize.QuadPart) > kMaxResourceBytes ||
            static_cast<unsigned long long>(fileSize.QuadPart) >
                static_cast<unsigned long long>((std::numeric_limits<size_t>::max)())) {
            CloseHandle(file);
            error = L"Compressed resource size is invalid or exceeds the 512 MiB limit";
            return false;
        }

        std::vector<std::uint8_t> compressed;
        try {
            compressed.resize(static_cast<size_t>(fileSize.QuadPart));
        }
        catch (...) {
            CloseHandle(file);
            error = L"Not enough memory to read the compressed resource";
            return false;
        }

        size_t offset = 0;
        while (offset < compressed.size()) {
            const size_t remaining = compressed.size() - offset;
            const DWORD request = static_cast<DWORD>(
                (std::min)(remaining, static_cast<size_t>(kReadChunkBytes)));
            DWORD bytesRead = 0;
            if (!ReadFile(file, compressed.data() + offset, request, &bytesRead, nullptr) ||
                bytesRead == 0) {
                CloseHandle(file);
                error = L"Could not read the complete compressed resource";
                return false;
            }
            offset += bytesRead;
        }
        CloseHandle(file);

        const unsigned long long restoredSize =
            ZSTD_getFrameContentSize(compressed.data(), compressed.size());
        if (restoredSize == ZSTD_CONTENTSIZE_ERROR ||
            restoredSize == ZSTD_CONTENTSIZE_UNKNOWN ||
            restoredSize == 0 ||
            restoredSize > kMaxResourceBytes ||
            restoredSize > static_cast<unsigned long long>((std::numeric_limits<size_t>::max)()) ||
            restoredSize > static_cast<unsigned long long>(MAXDWORD)) {
            error = L"Zstandard frame has an invalid or unsupported restored size";
            return false;
        }

        const size_t frameSize =
            ZSTD_findFrameCompressedSize(compressed.data(), compressed.size());
        if (ZSTD_isError(frameSize) || frameSize != compressed.size()) {
            error = L"Resource must contain exactly one complete Zstandard frame";
            return false;
        }

        try {
            output.resize(static_cast<size_t>(restoredSize));
        }
        catch (...) {
            error = L"Not enough memory to restore the compressed resource";
            return false;
        }

        const size_t actualSize = ZSTD_decompress(
            output.data(), output.size(), compressed.data(), compressed.size());
        if (ZSTD_isError(actualSize) || actualSize != output.size()) {
            output.clear();
            error = L"Zstandard decompression or frame checksum verification failed";
            return false;
        }

        return true;
    }
}
