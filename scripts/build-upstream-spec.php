<?php
// Builds openapi/api-docs.yaml like ninja:openapi, but orders each directory's
// part files by where their content sits in a reference spec (upstream's
// committed file, then ours), so the result diffs cleanly against it.
// usage: php build-upstream-spec.php <repo> <reference.yaml> <fallback.yaml> <out.yaml>
[$_, $repo, $refFile, $fallbackFile, $out] = $argv;
$ref = file_get_contents($refFile);
$fallback = file_get_contents($fallbackFile);
$p = "$repo/openapi";

function anchor(string $content): ?string
{
    // The first top-level key under paths:/schemas:/etc. is unique enough to locate the file.
    foreach (explode("\n", $content) as $line) {
        if (preg_match('/^ {2,4}\S.*:\s*$/', $line)) {
            return $line;
        }
    }
    return null;
}

function ordered(string $dir, string $ref, string $fallback, string $section = ''): array
{
    $files = [];
    foreach (new DirectoryIterator($dir) as $f) {
        if ($f->isFile() && ! $f->isDot()) {
            $files[] = $f->getFilename();
        }
    }
    // Search only the directory's own section: schema names also appear as example keys.
    $from = fn (string $text) => $section === '' ? 0 : (int) strpos($text, "\n  $section:\n");
    $pos = [];
    foreach ($files as $name) {
        $c = file_get_contents("$dir/$name");
        $a = anchor($c);
        $r = $a === null ? false : strpos($ref, "\n".$a."\n", $from($ref));
        $fb = $a === null ? false : strpos($fallback, "\n".$a."\n", $from($fallback));
        // Unknown to the reference: place by our own file's order, after the reference ones.
        $pos[$name] = $r !== false ? [0, $r] : ($fb !== false ? [1, $fb] : [2, $name]);
    }
    uasort($pos, fn ($x, $y) => $x <=> $y);
    return array_keys($pos);
}

$version = trim(file_get_contents("$repo/VERSION.txt"));
$parts = [preg_replace('/^  version:.*$/m', '  version: '.$version, file_get_contents("$p/info.yaml")), file_get_contents("$p/paths.yaml")];
foreach (ordered("$p/paths", $ref, $fallback) as $f) $parts[] = file_get_contents("$p/paths/$f");
$parts[] = file_get_contents("$p/components.yaml");
$parts[] = file_get_contents("$p/components/examples.yaml");
$parts[] = file_get_contents("$p/components/responses.yaml");
foreach (ordered("$p/components/responses", $ref, $fallback, 'responses') as $f) $parts[] = file_get_contents("$p/components/responses/$f");
$parts[] = file_get_contents("$p/components/parameters.yaml");
foreach (ordered("$p/components/parameters", $ref, $fallback, 'parameters') as $f) $parts[] = file_get_contents("$p/components/parameters/$f");
$parts[] = file_get_contents("$p/components/schemas.yaml");
foreach (ordered("$p/components/schemas", $ref, $fallback, 'schemas') as $f) $parts[] = file_get_contents("$p/components/schemas/$f");
$parts[] = file_get_contents("$p/misc/misc.yaml");

// Storage::append writes the first chunk as-is and prefixes later ones with PHP_EOL.
file_put_contents($out, implode(PHP_EOL, $parts));
