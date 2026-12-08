@echo off
setlocal
chcp 65001 >nul
echo ==========================================
echo   Pulse Client 构建
echo ==========================================
echo.

where cargo >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 cargo，请先安装 Rust: https://rustup.rs
    exit /b 1
)

echo [1/2] 编译 release 版本...
cargo build --release --manifest-path client\Cargo.toml
if errorlevel 1 (
    echo [错误] 编译失败
    exit /b 1
)

echo [2/2] 输出到 dist\
if not exist dist mkdir dist
copy /y client\target\release\pulse-client.exe dist\pulse-client.exe >nul
if errorlevel 1 (
    echo [错误] 复制失败
    exit /b 1
)

echo.
echo 完成：dist\pulse-client.exe
dir /b dist
endlocal
