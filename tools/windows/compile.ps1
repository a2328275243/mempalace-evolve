[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $Kit,
    [switch] $SmokeTest
)

$ErrorActionPreference = 'Stop'
$framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$destination = [IO.Directory]::CreateDirectory($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Kit)).FullName
$common = @(
    '/nologo', '/platform:x64', '/optimize+', '/codepage:65001', '/main:Launcher',
    "/win32icon:$PSScriptRoot\app.ico",
    "/reference:$framework\System.dll",
    "/reference:$framework\System.Core.dll"
)
$desktop = @(
    '/target:winexe', "/out:$destination\MemPalace.exe",
    "/resource:$PSScriptRoot\Main.xaml,Main.xaml",
    "/reference:$framework\System.Xaml.dll",
    "/reference:$framework\System.Web.Extensions.dll",
    "/reference:$framework\System.Drawing.dll",
    "/reference:$framework\System.Xml.dll",
    "/reference:$wpf\WindowsBase.dll",
    "/reference:$wpf\PresentationCore.dll",
    "/reference:$wpf\PresentationFramework.dll",
    "$PSScriptRoot\Desktop.cs",
    "$PSScriptRoot\Manager.cs",
    "$PSScriptRoot\Projects.cs",
    "$PSScriptRoot\Graph.cs",
    "$PSScriptRoot\Bridge.cs"
)
& $compiler @common @desktop "$PSScriptRoot\Launcher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Desktop compilation failed.' }
& $compiler @common /target:exe /define:CLI "/out:$destination\MemPalace-CLI.exe" "$PSScriptRoot\Launcher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Console compilation failed.' }
if ($SmokeTest) {
    $refs = @($common + $desktop | Where-Object { $_ -notmatch '^/(main|target|out):' })
    & $compiler /target:exe /main:Smoke "/out:$destination\Smoke.exe" @refs "$PSScriptRoot\Launcher.cs" "$PSScriptRoot\Smoke.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Component test compilation failed.' }
    & "$destination\Smoke.exe"
    if ($LASTEXITCODE -ne 0) { throw 'Component test failed.' }
}
