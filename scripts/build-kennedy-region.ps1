# Developer-only rebuild for the north-up regional flyby. No API keys or roster.
# See assets/maps/landmarks/KENNEDY-REGION.txt for source and projection.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $SourcePng,
    [switch] $Download,
    [string] $OutputJpg = (Join-Path $PSScriptRoot '../assets/maps/landmarks/kennedy-region.jpg')
)
$ErrorActionPreference = 'Stop'
$uri = 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/export' +
       '?bbox=-81.28,27.92,-79.92,29.28&bboxSR=4326&imageSR=4326&size=4096,4096&format=png32&transparent=true&f=image'
if ($Download) {
    if (Test-Path -LiteralPath $SourcePng) { throw 'Choose a new path for the public USGS export.' }
    & curl.exe --fail --silent --show-error --compressed --connect-timeout 15 --max-time 180 --output $SourcePng $uri
    if ($LASTEXITCODE) { throw 'USGS export failed.' }
}
if ((Get-FileHash -LiteralPath $SourcePng -Algorithm SHA256).Hash -ne
    'CBB4F6066CE10FEC890AD4E071C0CFED3E74E96D62BD457FFAE6AE6DD45D8CE5') {
    throw 'The USGS export differs from the reviewed map. Inspect imagery and offshore coverage before replacing it.'
}

Add-Type -AssemblyName System.Drawing
if (-not ('KennedyRegion' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
public static class KennedyRegion {
    static double Ease(double t) {
        t = Math.Min(1, Math.Max(0, t));
        return t*t*(3-2*t);
    }

    public static void Ocean(byte[] map) {
        // USGS imagery ends in a stair-step offshore. Feather the open water
        // across that boundary, preserving the georeferenced shoreline.
        const int n = 4096, feather = 40;
        int[] edge = new int[n];
        for (int y = 0; y < n; ++y) {
            int x = n;
            while (x > 0 && map[4*(n*y+x-1)+3] < 255) x--;
            if (x < 600 || x > 2700) throw new Exception("Unexpected offshore mask");
            edge[y] = x;
        }
        // Colour reference only. These samples of the outer beach in the
        // 1024px overview keep the tint aligned with the cape, not tile edges.
        int[] yRef = {0,64,128,150,156,192,256,320,384,416,448,480,520,568,
                      620,627,635,653,670,704,736,768,800,832,880,920,960,1024};
        int[] xRef = {186,214,252,271,278,296,337,381,424,445,473,496,530,542,
                      568,560,540,523,514,510,509,511,514,520,534,549,570,604};
        int i = 1;
        for (int y = 0; y < n; y++) {
            while (y > 4*yRef[i]) i++;
            double shore = 4*xRef[i-1] + (xRef[i]-xRef[i-1]) *
                (y-4.0*yRef[i-1]) / (yRef[i]-yRef[i-1]);
            double south = Ease((y-1800)/620.0);
            double north = 1-Ease((y-540)/720.0);
            for (int x = (int)shore+1; x < n; x++) {
                int p = 4*(n*y+x);
                double d = x-shore;
                double mix = 1;
                if (x < edge[y]) {
                    // Shortest distance to missing tiles in either direction.
                    int distance = Math.Min(edge[y]-x, feather);
                    for (int k = 1; k < distance; k++) {
                        if (y >= k) distance = Math.Min(distance, Math.Max(k, edge[y-k]-x));
                        if (y+k < n) distance = Math.Min(distance, Math.Max(k, edge[y+k]-x));
                    }
                    mix = Math.Max(Ease((d-13)/74), 1-Ease(distance/(double)feather)) * Ease(d/13);
                }
                double shelf = Math.Exp(-d/230);
                double ripple = 1.5*Math.Sin(x*.029-y*.018)+.75*Math.Cos(x*.087+y*.033);
                double red = 9+(27+32*north)*shelf+ripple;
                double green = 51+(33+16*north+28*south)*shelf+ripple;
                double blue = 84+(22+9*north+28*south)*shelf+ripple;
                map[p]   = (byte)Math.Round(map[p]   * (1-mix) + blue*mix);
                map[p+1] = (byte)Math.Round(map[p+1] * (1-mix) + green*mix);
                map[p+2] = (byte)Math.Round(map[p+2] * (1-mix) + red*mix);
                map[p+3] = 255;
            }
        }
    }
}
'@
}

$bitmap = [System.Drawing.Bitmap]::new((Resolve-Path -LiteralPath $SourcePng).Path)
try {
    if ($bitmap.Width -ne 4096 -or $bitmap.Height -ne 4096) { throw 'Unexpected dimensions' }
    $rect = [System.Drawing.Rectangle]::new(0,0,4096,4096)
    $lock = $bitmap.LockBits($rect, [System.Drawing.Imaging.ImageLockMode]::ReadWrite,
        [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    try {
        if ($lock.Stride -ne 16384) { throw 'Unexpected scanline layout' }
        $pixels = [byte[]]::new($lock.Stride*4096)
        [Runtime.InteropServices.Marshal]::Copy($lock.Scan0,$pixels,0,$pixels.Length)
        [KennedyRegion]::Ocean($pixels)
        [Runtime.InteropServices.Marshal]::Copy($pixels,0,$lock.Scan0,$pixels.Length)
    } finally { $bitmap.UnlockBits($lock) }

    $codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg'
    $options = [System.Drawing.Imaging.EncoderParameters]::new(1)
    try {
        $options.Param[0] = [System.Drawing.Imaging.EncoderParameter]::new([System.Drawing.Imaging.Encoder]::Quality, [long]94)
        $bitmap.Save($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputJpg),$codec,$options)
    } finally { $options.Dispose() }
} finally { $bitmap.Dispose() }
