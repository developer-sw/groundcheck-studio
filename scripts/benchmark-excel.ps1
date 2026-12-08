# Open only the downloaded, authored benchmark CSV. Keep the original file read-only.
param([Parameter(Mandatory)][string]$Ledger, [Parameter(Mandatory)][decimal]$LengthM,
      [Parameter(Mandatory)][decimal]$BaseWidth, [Parameter(Mandatory)][decimal]$DesignWidth)
$ErrorActionPreference = 'Stop'
$excel = New-Object -ComObject Excel.Application
$excel.Visible = $false
$excel.DisplayAlerts = $false
try {
    $book = $excel.Workbooks.Open((Resolve-Path -LiteralPath $Ledger).Path, 0, $true)
    $sheet = $book.Worksheets.Item(1)
    $positions = @{}
    foreach ($i in 2..$sheet.UsedRange.Rows.Count) {
        $positions[$sheet.Cells.Item($i,1).Text] = $i
    }
    foreach ($item in 'S-01','S-02','PAVE') {if (-not $positions.ContainsKey($item)) {throw 'Missing synthetic ledger item'}}
    $sheet.Cells.Item(1,6).Value2 = [double]$LengthM
    $sheet.Cells.Item(2,6).Value2 = [double]$BaseWidth
    $sheet.Cells.Item(3,6).Value2 = [double]$DesignWidth
    $sheet.Cells.Item(4,6).Formula = '=F1*(F3-F2)'
    $sheet.Cells.Item(5,6).Formula = '=F4*B' + $positions['PAVE']
    $excel.Calculate()
    [pscustomobject]@{s1=$sheet.Cells.Item($positions['S-01'],2).Value2;s2=$sheet.Cells.Item($positions['S-02'],2).Value2;
      price=$sheet.Cells.Item($positions['PAVE'],2).Value2;area=$sheet.Cells.Item(4,6).Value2;
      cost=$sheet.Cells.Item(5,6).Value2;version=$excel.Version;rows=$positions} | ConvertTo-Json -Compress
} finally {
    if ($book) {$book.Close($false)}
    $excel.Quit()
    if ($sheet) {[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($sheet)}
    if ($book) {[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($book)}
    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel)
}
