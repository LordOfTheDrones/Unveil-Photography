// The part of a RAW file that Unveil's engine reads (python/rawpy.py), through LibRaw: https://www.libraw.org
#include <cstring>
#include "libraw/libraw.h"

namespace {
struct Reader : LibRaw {
    void settle_black() { adjust_bl(); }        // the black level of each colour, in color.cblack[0..3]
};
struct Info {
    int raw_width, raw_height, row_length;      // row_length: pixels from one row to the next
    int top, left, height, width, flip;
    unsigned filters;
    int white;
    int black[4];
    float as_shot[4], daylight[4], cam_xyz[4][3];
    char colours[8];
    unsigned char pattern[36];                  // the colour of each photosite, 6 x 6
};
}  // namespace

#define OUT __attribute__((visibility("default")))

extern "C" {
// Opens and unpacks a RAW file. nullptr and a message if it can't be read.
OUT void *unveil_raw_open(const char *path, char *message, int room) {
    Reader *r = nullptr;
    int e = LIBRAW_UNSPECIFIED_ERROR;
    try {
        r = new Reader();
        e = r->open_file(path);
        if (e == LIBRAW_SUCCESS) e = r->unpack();
        if (e == LIBRAW_SUCCESS) {
            r->settle_black();
            return r;
        }
    } catch (...) {
    }
    std::strncpy(message, libraw_strerror(e), room - 1);
    message[room - 1] = 0;
    delete r;
    return nullptr;
}

OUT void unveil_raw_info(void *handle, Info *i) {
    Reader &r = *static_cast<Reader *>(handle);
    const auto &s = r.imgdata.sizes;
    const auto &kept = r.imgdata.rawdata.color;
    *i = Info{};
    i->raw_width = s.raw_width;
    i->raw_height = s.raw_height;
    i->row_length = s.raw_pitch ? s.raw_pitch / 2 : s.raw_width;
    i->top = s.top_margin;
    i->left = s.left_margin;
    i->height = s.height;
    i->width = s.width;
    i->flip = s.flip;
    i->filters = r.imgdata.idata.filters;
    i->white = kept.maximum;
    for (int c = 0; c < 4; c++) {
        i->black[c] = r.imgdata.color.cblack[c];
        i->as_shot[c] = kept.cam_mul[c];
        i->daylight[c] = kept.pre_mul[c];
        for (int k = 0; k < 3; k++) i->cam_xyz[c][k] = kept.cam_xyz[c][k];
    }
    std::memcpy(i->colours, r.imgdata.idata.cdesc, 4);
    for (int y = 0; y < 6; y++)                 // counted from the first photosite of the whole sensor
        for (int x = 0; x < 6; x++) i->pattern[y * 6 + x] = r.COLOR(y + 12 - s.top_margin % 12, x + 12 - s.left_margin % 12);
}

// The mosaic (raw_height rows of row_length), or nullptr for files without one.
OUT unsigned short *unveil_raw_mosaic(void *handle) { return static_cast<Reader *>(handle)->imgdata.rawdata.raw_image; }

OUT void unveil_raw_close(void *handle) { delete static_cast<Reader *>(handle); }
}
