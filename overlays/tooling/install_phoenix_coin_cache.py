"""Install an exact, precomputed coin table only for its qualified source."""

import hashlib
from pathlib import Path
import re
import shutil


INPUTS = {
    "coin_sampler.cpp": "3fb4d0e15b5f51dade60d1dc64eab7147e5640ec004ef67334b8394799b8bf93",
    "coin_sampler.h": "033c18e4ee328d05c6e474bab0640956ba47c845b8d67461aae78f76641a9664",
    "clean_coins.cpp": "32df46edb37d83ba3550032d9dc2a3fda2547fcb6c54b6f33c034015951fb97b",
    "clean_coins.h": "69144bb40b0d1c9b30e19671be2fd34588483f7442805eeb0171a8d177f36ebb",
}
CACHE_SHA = "3be7d9e5d3b5253b2b586088ae3962f7d83438fdd6dac5df62033c6fbb92cb34"
CACHE_FNV = 989807929


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_once(code, before, after):
    if code.count(before) != 1:
        raise ValueError("Unexpected upstream coin sampler patch context")
    return code.replace(before, after)


def install(firmware):
    source = firmware / "src"
    config = firmware / "platformio.ini"
    configuration = config.read_text()
    if "COIN_SAMPLER_PACKED" in configuration:
        raise ValueError("Coin cache is already configured")

    platform = re.search(r"(?m)^platform[ \t]*=[ \t]*(\S+)[ \t]*$", configuration)
    board = re.search(r"(?m)^board[ \t]*=[ \t]*(\S+)[ \t]*$", configuration)
    if not platform or not board or (platform[1], board[1]) != ("espressif32@6.12.0", "esp32-s3-devkitc-1"):
        return {"mode": "native", "reason": "board or platform changed"}
    for name, expected in INPUTS.items():
        path = source / name
        if not path.is_file() or digest(path) != expected:
            return {"mode": "native", "reason": name + " changed"}

    cache = Path(__file__).parents[1] / "phoenix/coin-cache"
    if digest(cache / "coin_cache_data.inc") != CACHE_SHA:
        raise ValueError("Packed coin cache failed its digest check")
    configured = replace_once(configuration, 'build_flags =\n', 'build_flags =\n    -DCOIN_SAMPLER_PACKED=1\n')
    file = source / 'coin_sampler.cpp'
    draft = file.read_text()
    draft = replace_once(draft, '#include "clean_coins.h"\n', '''#include "clean_coins.h"
#if defined(COIN_SAMPLER_PACKED)
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <rom/miniz.h>
#include "coin_cache_expand.h"
#endif
''')
    draft = replace_once(draft, 'int radius(unsigned size)', '#if !defined(COIN_SAMPLER_PACKED)\nint radius(unsigned size)')
    draft = replace_once(draft, "Info stats;\n", """Info stats;
#if defined(COIN_SAMPLER_PACKED)
Timing timing{};
#endif
""")
    draft = replace_once(draft, ''' return false;
}
}
bool prepare(){
 if(stats.ready)return true;
''', ''' return false;
}
#endif
}
bool prepare(){
 if(stats.ready)return true;
#if defined(COIN_SAMPLER_PACKED)
 using namespace packed_cache;
 const auto began=esp_timer_get_time();
 auto* storage=static_cast<uint8_t*>(allocate(cacheBytes));
 if(!storage)return false;
 auto* decoder=static_cast<tinfl_decompressor*>(heap_caps_malloc(sizeof(tinfl_decompressor),
     MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT));
 timing.internalInflater=decoder!=nullptr;
 if(!decoder)decoder=static_cast<tinfl_decompressor*>(allocate(sizeof(tinfl_decompressor)));
 if(!decoder){std::free(storage);return false;}
 const auto allocated=esp_timer_get_time();
 timing.allocateUs=uint32_t(allocated-began);
 tinfl_init(decoder);
 size_t packed=sizeof(packedCoinCache),unpacked=packedCoinDecodedBytes;
 auto* destination=inflateDestination(storage);
 const auto status=tinfl_decompress(decoder,packedCoinCache,&packed,destination,destination,
     &unpacked,TINFL_FLAG_PARSE_ZLIB_HEADER|TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
 std::free(decoder);
 auto last=esp_timer_get_time();
 timing.inflateUs=uint32_t(last-allocated);
 if(status!=TINFL_STATUS_DONE||packed!=sizeof(packedCoinCache)||unpacked!=packedCoinDecodedBytes
     ||!expand(storage,[&](Stage stage){
      const auto now=esp_timer_get_time();
      const auto elapsed=uint32_t(now-last);
      if(stage==Stage::Maps)timing.mapsUs=elapsed;
      else if(stage==Stage::Texels)timing.texelsUs=elapsed;
      else timing.verifyUs=elapsed;
      last=now;
     })){
  std::free(storage);
  return false;
 }
 mapData=reinterpret_cast<Map*>(storage);
 rowData=reinterpret_cast<Row*>(storage+mapBytes);
 texelData=reinterpret_cast<uint32_t*>(storage+mapBytes+rowBytes);
 phaseData=reinterpret_cast<Span*>(storage+mapBytes+rowBytes+texelBytes);
 stats={true,uint32_t(cacheBytes),entryCount,rowCount};
 return true;
#else
''')
    draft = replace_once(draft, ''' stats={true,uint32_t(metaBytes+entries*sizeof(uint32_t)+spans*sizeof(Span)),entries,rows};return true;
}
Info info()''', ''' stats={true,uint32_t(metaBytes+entries*sizeof(uint32_t)+spans*sizeof(Span)),entries,rows};return true;
#endif
}
Info info()''')
    draft = replace_once(draft, "Info info(){return stats;}\n", """Info info(){return stats;}
#if defined(COIN_SAMPLER_PACKED)
Timing packedTiming(){return timing;}
#endif
""")
    draft = replace_once(draft, 'uint32_t decodedHash(){if(!stats.ready)return 0;static const uint32_t value=verifyHash();return value;}','''uint32_t decodedHash(){
 if(!stats.ready)return 0;
#if defined(COIN_SAMPLER_PACKED)
 return packed_cache::packedCoinFNV;
#else
 static const uint32_t value=verifyHash();return value;
#endif
}''')
    header = source / "coin_sampler.h"
    declaration = replace_once(header.read_text(), "uint32_t verifyHash();\n", """uint32_t verifyHash();
#if defined(COIN_SAMPLER_PACKED)
struct Timing {
 uint32_t allocateUs,inflateUs,mapsUs,texelsUs,verifyUs;
 bool internalInflater;
};
Timing packedTiming();
#endif
""")
    file.write_text(draft)
    header.write_text(declaration)
    for piece in ('coin_cache_data.inc', 'coin_cache_expand.h'):
        shutil.copy2(cache / piece, source / piece)
    config.write_text(configured)
    return {"mode": "packed", "cache_fnv1a": CACHE_FNV, "payload_sha256": CACHE_SHA, "source_sha256": INPUTS}
