param(
    [Parameter(Mandatory=$true)][string]$RawPath,
    [Parameter(Mandatory=$true)][string]$OutputDir
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
if ([Environment]::Is64BitProcess) { throw 'Use 32-bit Windows PowerShell with Waters DAC.' }
$source = Get-Item -LiteralPath $RawPath
if (!$source.PSIsContainer -or $source.Extension -ne '.raw' -or
    !(Test-Path -LiteralPath (Join-Path $source.FullName '_FUNCTNS.INF') -PathType Leaf)) {
    throw 'Input is not a recognized Waters RAW directory.'
}
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (Test-Path -LiteralPath $target) { throw 'Output directory already exists.' }
$parent = [IO.Directory]::GetParent($target)
if (!$parent.Exists) { throw 'Output parent does not exist.' }
if ($target -match '(?i)(^|[\\/])[^\\/]+\.raw([\\/]|$)') { throw 'Output must be outside RAW directories.' }
$stage = Join-Path $parent.FullName ('.waters-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $stage
$bin = Join-Path $stage 'scans.bin'
$csv = Join-Path $stage 'scans.bin.csv'
$manifest = Join-Path $stage 'channels.json'
$writer = $null
$flags = $null
try {
    $fn = New-Object -ComObject DACFunctionInfo.DACFunctionInfo
    $sp = New-Object -ComObject DACSpectrum.DACSpectrum
    $st = New-Object -ComObject DACScanStats.DACScanStats
    $ch = $null
    $dlls = [ordered]@{}
    foreach ($prog in @('DACFunctionInfo','DACSpectrum','DACScanStats','DACChromatogram','DACExperimentInfo')) {
        if (!(Test-Path "Registry::HKEY_CLASSES_ROOT\$prog.$prog\CLSID")) { continue }
        $cls = (Get-Item "Registry::HKEY_CLASSES_ROOT\$prog.$prog\CLSID").GetValue('')
        $dll = (Get-Item "Registry::HKEY_CLASSES_ROOT\CLSID\$cls\InprocServer32").GetValue('')
        $algorithm = [Security.Cryptography.SHA256]::Create()
        try { $hash = [BitConverter]::ToString($algorithm.ComputeHash([IO.File]::ReadAllBytes($dll))).Replace('-','').ToLowerInvariant() }
        finally { $algorithm.Dispose() }
        $dlls[$prog] = [ordered]@{name=[IO.Path]::GetFileName($dll); version=(Get-Item -LiteralPath $dll).VersionInfo.FileVersion; sha256=$hash}
    }
    $raw = $source.FullName
    $extern = Join-Path $raw '_extern.inf'
    $modes = @{}
    if ([IO.File]::Exists($extern)) {
        $section = $null
        foreach ($line in [IO.File]::ReadLines($extern)) {
            if ($line -match '^Instrument Parameters - Function (\d+):\s*$') { $section = [int]$Matches[1] }
            elseif ($null -ne $section -and $line -match '^Polarity\s+(.+)$') {
                $modes[$section] = $Matches[1].Trim()
                $section = $null
            }
        }
    }
    if ($dlls.Contains('DACExperimentInfo')) {
        $experiment = New-Object -ComObject DACExperimentInfo.DACExperimentInfo
        if ($experiment.GetExperimentInfo($raw) -eq 0) {
            $section = $null
            foreach ($line in ($experiment.ExperimentText -split "[\r\n]+")) {
                if ($line -match '^\s*Function\s+(\d+)\s*$') { $section = [int]$Matches[1] }
                elseif ($null -ne $section -and $line -match '^\s*Ionization mode:\s*(.+?)\s*([+-])\s*$') {
                    $mode = $Matches[1] + $Matches[2]
                    $sign = $Matches[2]
                    if ($modes[$section] -match '(positive|negative|\+|-)$') {
                        $extSign = if ($Matches[1] -in @('+','positive')) { '+' } else { '-' }
                        if ($extSign -ne $sign) { throw "Conflicting polarities for F$section." }
                    } else { $modes[$section] = $mode }
                    $section = $null
                }
            }
        }
    }
    $functions = @()
    $curves = @()
    $writer = New-Object IO.BinaryWriter([IO.File]::Create($bin))
    $flags = [IO.File]::CreateText($csv)
    $flags.WriteLine('function,scan,continuum,overload')
    $count = $fn.GetNumFunctions($raw)
    if ($count -lt 1) { throw 'DAC found no acquisition functions.' }
    for ($f=1; $f -le $count; $f++) {
        if ($fn.GetFunctionInfo($raw,$f) -ne 0) { throw "Cannot read function $f." }
        $kind = [string]$fn.FunctionType
        $n = [int]$fn.NumScans
        if ($n -lt 1) { throw "Empty function F$f." }
        $label = $modes[$f]
        $polarity = 'unknown'
        if ($label -match '(\+|positive)$') { $polarity = '+' }
        elseif ($label -match '(-|negative)$') { $polarity = '-' }
        $info = [ordered]@{function=$f; type=$kind; scans=$n; polarity=$polarity; acquisition_mode=$label}
        $functions += $info
        if ($kind -in @('SIR','MRM')) {
            if ($null -eq $ch) { $ch = New-Object -ComObject DACChromatogram.DACChromatogram }
            $channels = [int]$fn.NumSegments
            if ($kind -eq 'SIR') {
                $q1 = @($fn.SIRChannels)
            } else {
                $q1 = @($fn.MRMParents)
                $q3 = @($fn.MRMDaughters)
                if ($q3.Count -ne $channels) { throw "Incomplete daughter masses at F$f." }
            }
            if ($channels -lt 1 -or $q1.Count -ne $channels) { throw "Incomplete channel metadata at F$f." }
            $info['chromatogram_channels'] = $channels
            for ($i=0; $i -lt $channels; $i++) {
                $id = $i + 1
                if ($ch.GetChromatogram($raw,$f,0,1,$n,0,"Ch$id") -ne 0) { throw "DAC chromatogram read failed at F$f/Ch$id." }
                $curve = [ordered]@{function=$f; channel_index=$id; times=@($ch.Times); signal=@($ch.Intensities); scans=@($ch.Scans)}
                if ($ch.NumScans -lt 1 -or $curve.times.Count -ne $ch.NumScans -or $curve.signal.Count -ne $ch.NumScans -or
                    $curve.scans.Count -ne $ch.NumScans) { throw "Incomplete chromatogram at F$f/Ch$id." }
                if ($kind -eq 'SIR') { $curve['channel'] = $q1[$i] }
                else { $curve['precursor_mz'] = $q1[$i]; $curve['product_mz'] = $q3[$i] }
                $curves += $curve
            }
            continue
        }
        if ($fn.NumSegments -ne 0) { throw "Segmented function F$f requires a validated numeric export." }
        $previous = [double]::NegativeInfinity
        for ($scan=1; $scan -le $n; $scan++) {
            if ($st.GetScanStats($raw,$f,0,$scan) -ne 0 -or $sp.GetSpectrum($raw,$f,0,$scan) -ne 0) {
                throw "DAC scan read failed at F$f/$scan."
            }
            [single]$rt = $st.RetnTime
            [single[]]$axis = $sp.Masses
            [single[]]$signal = $sp.Intensities
            if ([single]::IsNaN($rt) -or [single]::IsInfinity($rt) -or $rt -le $previous -or
                $axis.Length -ne $signal.Length) { throw "Invalid scan at F$f/$scan." }
            $previous = $rt
            $writer.Write([int]$f)
            $writer.Write([int]$scan)
            $writer.Write($rt)
            $writer.Write([int]$axis.Length)
            $bytes = [byte[]]::new($axis.Length * 4)
            [Buffer]::BlockCopy($axis,0,$bytes,0,$bytes.Length)
            $writer.Write($bytes)
            [Buffer]::BlockCopy($signal,0,$bytes,0,$bytes.Length)
            $writer.Write($bytes)
            $flags.WriteLine(('{0},{1},{2},{3}' -f $f,$scan,[int]$st.Continuum,[int]$st.Overload))
        }
    }
    $writer.Dispose()
    $flags.Dispose()
    $instrument = $null
    $header = Join-Path $raw '_HEADER.TXT'
    if ([IO.File]::Exists($header)) {
        foreach ($line in [IO.File]::ReadLines($header)) {
            if ($line -match '^\$\$ Instrument:\s*(.+?)\s*$') { $instrument = $Matches[1]; break }
        }
    }
    $metadata = [ordered]@{format='waters-dac-profile-v1'; reader='Waters DAC COM'; reader_dlls=$dlls; instrument=$instrument; rt_unit='min'; profile_file='scans.bin'; functions=$functions; curves=$curves}
    [IO.File]::WriteAllText($manifest, ($metadata | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
    [IO.Directory]::Move($stage,$target)
} finally {
    if ($null -ne $writer) { $writer.Dispose() }
    if ($null -ne $flags) { $flags.Dispose() }
    if ([IO.Directory]::Exists($stage)) {
        foreach ($path in @($bin,$csv,$manifest)) { if ([IO.File]::Exists($path)) { [IO.File]::Delete($path) } }
        [IO.Directory]::Delete($stage)
    }
}
