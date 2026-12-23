param([Parameter(Mandatory=$true)][string]$CasePath,[Parameter(Mandatory=$true)][string]$OutputDirectory)
$ErrorActionPreference='Stop'
$resultPath=Join-Path $OutputDirectory 'result.json'
$stdoutPath=Join-Path $OutputDirectory 'inspection.log'
$stderrPath=Join-Path $OutputDirectory 'engine-error.log'
$job=$null
$source=$null
$macroHash=$null
$contractHash=$null
$stopStatus='error'
$inspectionDeadline=[DateTime]::UtcNow.AddMinutes(30)
function Assert-InspectionActive {
  if([DateTime]::UtcNow -ge $inspectionDeadline){$script:stopStatus='timeout';throw 'The inspection timed out.'}
}
function Stop-Inspection {
  if($script:job){
    $script:job.Stop()
    $until=[DateTime]::UtcNow.AddSeconds(10)
    while($script:job.IsRunning()){
      if([DateTime]::UtcNow -ge $until){throw 'Could not verify the inspection job is empty.'}
      Start-Sleep -Milliseconds 100
    }
    $script:job.Dispose();$script:job=$null
  }
}
function Invoke-BoundedCompiler {
  param([string]$Executable,[string]$Arguments,[string]$WorkingDirectory,[ValidateRange(1,60000)][int]$TimeoutMilliseconds=60000)
  Assert-InspectionActive
  $script:job=[InspectionJob]::new()
  $log=Join-Path $WorkingDirectory 'compile.log'
  try {
    $script:job.Start($env:ComSpec,('/d /s /c ""'+$Executable+'" '+$Arguments+' > "'+$log+'" 2>&1"'),$WorkingDirectory)
    $until=[DateTime]::UtcNow.AddMilliseconds($TimeoutMilliseconds)
    while($script:job.IsRunning()){
      Assert-InspectionActive
      if([DateTime]::UtcNow -ge $until){throw 'Inspector compilation exceeded its safety limit. The owned compiler was stopped; no simulation was loaded.'}
      Start-Sleep -Milliseconds 100
    }
    return $script:job.GetExitCode()
  } finally {Stop-Inspection}
}
function Save-Result([bool]$ok,[string]$message) {
  $result=@{schema_version=1;star_build='20.04.007-R8';ok=$ok;message=$message;source=$source;log_file='inspection.log';inspected_at=[DateTime]::UtcNow.ToString('o');inspector_sha256=$macroHash;state_helper_sha256=$contractHash}
  [IO.File]::WriteAllText($resultPath,($result | ConvertTo-Json -Depth 6),[Text.UTF8Encoding]::new($false))
}
try {
  Add-Type -Path (Join-Path $PSScriptRoot 'InspectionJob.cs')
  [InspectionHost]::WatchParentInput()
  Assert-InspectionActive
  if($CasePath -match '["&|<>^%!\r\n]' -or $OutputDirectory -match '["&|<>^%!\r\n]' -or $CasePath.StartsWith('\\')) {throw 'Unsupported path. Use a local path without command-special characters.'}
  $case=Get-Item -LiteralPath $CasePath
  if($case.PSIsContainer -or $case.Extension -ine '.sim'){throw 'Choose a local .sim file.'}
  if(([IO.DriveInfo]::new($case.PSDrive.Root)).DriveType -ne [IO.DriveType]::Fixed){throw 'Choose a file on a fixed local drive.'}
  if($case.Length -gt 2GB){throw 'This prototype inspects setups up to 2 GiB. Large meshed/solved cases need a separate memory-controlled inspection workflow.'}
  if(-not (Test-Path -LiteralPath $OutputDirectory -PathType Container)){throw 'Inspection output directory is missing.'}
  $beforeSize=$case.Length
  $beforeTime=$case.LastWriteTimeUtc
  $beforeHash=(Get-FileHash -LiteralPath $CasePath -Algorithm SHA256).Hash.ToLowerInvariant()
  $source=@{path=$case.FullName;size_bytes=$beforeSize;modified_at=$beforeTime.ToString('o');sha256=$beforeHash}
  $os=Get-CimInstance Win32_OperatingSystem
  if($os.FreePhysicalMemory/1MB -lt 16){throw 'At least 16 GiB of free system RAM is required for this setup inspection. Close other applications and retry.'}
  $install='C:\Program Files\Siemens\20.04.007-R8\STAR-CCM+20.04.007-R8'
  $star=Join-Path $install 'star\bin\starccm+.bat'
  $javac='C:\Program Files\Siemens\20.04.007-R8\jdk\win64\jdk21.0.5\bin\javac.exe'
  $platform=Join-Path $install 'star\lib\java\platform'
  if(-not (Test-Path -LiteralPath $star) -or -not (Test-Path -LiteralPath $javac)){throw 'STAR-CCM+ 20.04.007-R8 was not found at the path set in this script.'}
  $macro=Join-Path $OutputDirectory 'InspectSetup.java'
  # Append the one authoritative package-private helper to both compilation units.
  # This avoids relying on unverified STAR macro classpath/dependency behaviour.
  $contractSource=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'SavedStateContract.java')).Replace("`r`n","`n")
  $digest=[Security.Cryptography.SHA256]::Create()
  try {$contractHash=([BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($contractSource)))).Replace('-','').ToLowerInvariant()} finally {$digest.Dispose()}
  $macroSource=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'InspectSetup.java')).Replace("`r`n","`n")+"`n"+$contractSource
  [IO.File]::WriteAllText($macro,$macroSource,[Text.UTF8Encoding]::new($false))
  $macroHash=(Get-FileHash -LiteralPath $macro -Algorithm SHA256).Hash.ToLowerInvariant()
  $classpath=$platform+'\modules\ext\*;'+$platform+'\modules\*;'+$platform+'\core\*'
  $compileExit=Invoke-BoundedCompiler -Executable $javac -Arguments ('-proc:none -classpath "'+$classpath+'" "'+$macro+'"') -WorkingDirectory $OutputDirectory
  if($compileExit -ne 0){throw ('The inspector did not compile against the installed STAR version (compiler exit '+$compileExit+'). No simulation was loaded.')}
  # All executable locations and flags are app-owned. Reject cmd metacharacters above.
  # -readonly prevents simulation saves, including STAR batch autosave.
  $arguments='/d /s /c ""'+$star+'" -readonly -np 1 -noretry -batch "'+$macro+'" "'+$case.FullName+'" > "'+$stdoutPath+'" 2> "'+$stderrPath+'""'
  Assert-InspectionActive
  $job=[InspectionJob]::new()
  $job.Start($env:ComSpec,$arguments,$OutputDirectory)
  $peak=0.0
  $starDeadline=[DateTime]::UtcNow.AddMinutes(5)
  while($job.IsRunning()) {
    Assert-InspectionActive
    if([DateTime]::UtcNow -ge $starDeadline){$stopStatus='timeout';throw 'Inspection stopped at its 5 minute STAR safety limit.'}
    $peak=[math]::Max($peak,$job.GetPeakGiB())
    $free=(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB
    if($peak -gt 20 -or $free -lt 12){throw 'Inspection stopped at the 20 GiB process / 12 GiB system reserve safety limit.'}
    Start-Sleep -Milliseconds 200
  }
  $exitCode=$job.GetExitCode()
  Stop-Inspection
  Assert-InspectionActive
  $after=Get-Item -LiteralPath $CasePath
  $afterHash=(Get-FileHash -LiteralPath $CasePath -Algorithm SHA256).Hash.ToLowerInvariant()
  if((Get-FileHash -LiteralPath $macro -Algorithm SHA256).Hash.ToLowerInvariant() -ne $macroHash){throw 'Inspector code changed during execution. Results rejected.'}
  if($beforeSize -ne $after.Length -or $beforeTime -ne $after.LastWriteTimeUtc -or $beforeHash -ne $afterHash){throw 'The source file changed during inspection. These settings are not current; inspect the file again after saving finishes.'}
  $raw=[IO.File]::ReadAllText($stdoutPath)
  if($exitCode -ne 0 -or -not $raw.Contains('AERO_INSPECT_END')){throw ('STAR did not complete the read-only inspection (process exit '+$exitCode+'). The application has not accepted these results. See local inspection logs for licensing or loading errors.')}
  Assert-InspectionActive
  $stopStatus='complete'
  Save-Result $true ('Setup inspected; source SHA-256 unchanged. Peak inspector private memory: '+[math]::Round($peak,2)+' GiB. This is not a solve RAM estimate.')
} catch {
  $failure=$_.Exception.Message
  Save-Result $false $failure
} finally {
  # Closing the non-inherited job handle kills all remaining descendants,
  # including when a stop/query failed. Node waits for this host to exit.
  if($job){$job.Dispose();$job=$null}
}
if($stopStatus -ne 'complete'){exit 1}
