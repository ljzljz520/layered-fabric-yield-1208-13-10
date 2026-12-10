// Native multi-layer fabric contour census engine.
//
// One batch call checks every (layer, piece) pair with exact integer contour
// inclusion (closed-region semantics: boundary contact is allowed).
//
// ABI (see fabric_nesting/native.py):
//   int nls_batch_check(
//       const int32_t* layer_xy,  // interleaved x,y, all layer vertices
//       const int32_t* layer_off, // L+1 vertex offsets
//       int32_t n_layers,
//       const int32_t* piece_xy,  // interleaved x,y, all piece vertices
//       const int32_t* piece_off, // P+1 vertex offsets
//       int32_t n_pieces,
//       const int32_t* piece_bbox,// P*4 interleaved minx,miny,maxx,maxy
//                                 // (may be NULL; computed internally)
//       int64_t* out_counts,     // L outputs
//       int32_t* out_ids,        // optional L*ids_stride, per-layer piece idx
//       int32_t ids_stride,      // usually n_pieces; 0 when out_ids NULL
//       int32_t n_threads)
//
// Returns 0 on success, negative on invalid arguments.

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <thread>
#include <vector>

namespace {

using i32 = int32_t;
using i64 = int64_t;

constexpr int NLS_OK = 0;
constexpr int NLS_BAD_ARG = -1;

inline i64 cross3(i64 ax, i64 ay, i64 bx, i64 by, i64 cx, i64 cy) {
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
}

struct LayerMeta {
    const i32* xy;
    i32 n;
    i32 minx, miny, maxx, maxy;
    bool axis_rect;
};

// Closed point-in-polygon, exact integer ray casting. Mirrors
// fabric_nesting/geometry.py:point_in_or_on.
bool point_in_or_on(i32 px, i32 py, const i32* xy, i32 n) {
    bool inside = false;
    for (i32 i = 0; i < n; ++i) {
        i32 ax = xy[2 * i];
        i32 ay = xy[2 * i + 1];
        i32 j = (i + 1 == n) ? 0 : i + 1;
        i32 bx = xy[2 * j];
        i32 by = xy[2 * j + 1];

        if (cross3(ax, ay, bx, by, px, py) == 0 &&
            px >= std::min(ax, bx) && px <= std::max(ax, bx) &&
            py >= std::min(ay, by) && py <= std::max(ay, by)) {
            return true;
        }
        if ((ay > py) != (by > py)) {
            i64 dy = static_cast<i64>(by) - ay;
            i64 num = (static_cast<i64>(ax) - px) * dy +
                      (static_cast<i64>(bx) - ax) *
                          (static_cast<i64>(py) - ay);
            if ((num > 0) == (dy > 0)) inside = !inside;
        }
    }
    return inside;
}

bool proper_cross(i32 ax, i32 ay, i32 bx, i32 by, i32 cx, i32 cy,
                 i32 dx, i32 dy) {
    i64 o1 = cross3(ax, ay, bx, by, cx, cy);
    i64 o2 = cross3(ax, ay, bx, by, dx, dy);
    i64 o3 = cross3(cx, cy, dx, dy, ax, ay);
    i64 o4 = cross3(cx, cy, dx, dy, bx, by);
    bool ab = (o1 > 0 && o2 < 0) || (o1 < 0 && o2 > 0);
    bool cd = (o3 > 0 && o4 < 0) || (o3 < 0 && o4 > 0);
    return ab && cd;
}

bool axis_aligned_rect(const i32* xy, i32 n, i32& x0, i32& y0, i32& x1,
                       i32& y1) {
    if (n != 4) return false;
    i32 xs[4] = {xy[0], xy[2], xy[4], xy[6]};
    i32 ys[4] = {xy[1], xy[3], xy[5], xy[7]};
    x0 = x1 = xs[0];
    y0 = y1 = ys[0];
    for (int k = 1; k < 4; ++k) {
        x0 = std::min(x0, xs[k]);
        x1 = std::max(x1, xs[k]);
        y0 = std::min(y0, ys[k]);
        y1 = std::max(y1, ys[k]);
    }
    if (x0 == x1 || y0 == y1) return false;
    int corner_mask = 0;
    for (int k = 0; k < 4; ++k) {
        if (!((xs[k] == x0 || xs[k] == x1) && (ys[k] == y0 || ys[k] == y1)))
            return false;
        int cx = (xs[k] == x0) ? 0 : 1;
        int cy = (ys[k] == y0) ? 0 : 1;
        int bit = 1 << (cx * 2 + cy);
        if (corner_mask & bit) return false;  // repeated corner
        corner_mask |= bit;
        int j = (k + 1 == 4) ? 0 : k + 1;
        if (xs[k] != xs[j] && ys[k] != ys[j]) return false;  // diagonal edge
    }
    return corner_mask == 0b1111;
}

bool piece_within_layer(const LayerMeta& L, const i32* pxy, i32 pn) {
    // Stage 3: generic exact contour inclusion. The bbox gate and the
    // rectangular fast path are applied by the caller.
    for (i32 i = 0; i < pn; ++i) {
        if (!point_in_or_on(pxy[2 * i], pxy[2 * i + 1], L.xy, L.n))
            return false;
    }
    for (i32 i = 0; i < pn; ++i) {
        i32 ax = pxy[2 * i];
        i32 ay = pxy[2 * i + 1];
        i32 j = (i + 1 == pn) ? 0 : i + 1;
        i32 bx = pxy[2 * j];
        i32 by = pxy[2 * j + 1];
        for (i32 k = 0; k < L.n; ++k) {
            i32 cx = L.xy[2 * k];
            i32 cy = L.xy[2 * k + 1];
            i32 l = (k + 1 == L.n) ? 0 : k + 1;
            i32 dx = L.xy[2 * l];
            i32 dy = L.xy[2 * l + 1];
            if (proper_cross(ax, ay, bx, by, cx, cy, dx, dy)) return false;
        }
    }
    return true;
}

}  // namespace

extern "C" {

int nls_batch_check(
    const i32* layer_xy, const i32* layer_off, i32 n_layers,
    const i32* piece_xy, const i32* piece_off, i32 n_pieces,
    const i32* piece_bbox, i64* out_counts, i32* out_ids, i32 ids_stride,
    i32 n_threads) {
    if (layer_xy == nullptr || layer_off == nullptr || piece_xy == nullptr ||
        piece_off == nullptr || out_counts == nullptr || n_layers <= 0 ||
        n_pieces <= 0) {
        return NLS_BAD_ARG;
    }
    if (out_ids != nullptr && ids_stride < n_pieces) return NLS_BAD_ARG;
    if (n_threads <= 0) n_threads = 4;
    if (n_threads > n_layers) n_threads = n_layers;

    std::vector<LayerMeta> layers(n_layers);
    for (i32 li = 0; li < n_layers; ++li) {
        i32 v0 = layer_off[li];
        i32 v1 = layer_off[li + 1];
        if (v1 <= v0) return NLS_BAD_ARG;
        LayerMeta& L = layers[li];
        L.xy = layer_xy + 2 * v0;
        L.n = v1 - v0;
        L.minx = L.maxx = L.xy[0];
        L.miny = L.maxy = L.xy[1];
        for (i32 k = 0; k < L.n; ++k) {
            L.minx = std::min(L.minx, L.xy[2 * k]);
            L.maxx = std::max(L.maxx, L.xy[2 * k]);
            L.miny = std::min(L.miny, L.xy[2 * k + 1]);
            L.maxy = std::max(L.maxy, L.xy[2 * k + 1]);
        }
        i32 rx0, ry0, rx1, ry1;
        L.axis_rect = axis_aligned_rect(L.xy, L.n, rx0, ry0, rx1, ry1);
        if (L.axis_rect) {
            L.minx = rx0;
            L.miny = ry0;
            L.maxx = rx1;
            L.maxy = ry1;
        }
    }

    const bool collect_ids = (out_ids != nullptr);

    auto process_layer = [&](i32 li) {
        const LayerMeta& L = layers[li];
        i64 cnt = 0;
        i32 id_pos = 0;
        for (i32 p = 0; p < n_pieces; ++p) {
            i32 pv0 = piece_off[p];
            i32 pv1 = piece_off[p + 1];
            i32 pn = pv1 - pv0;
            const i32* pxy = piece_xy + 2 * pv0;

            i32 pb_minx, pb_miny, pb_maxx, pb_maxy;
            if (piece_bbox != nullptr) {
                const i32* pb = piece_bbox + 4 * p;
                pb_minx = pb[0];
                pb_miny = pb[1];
                pb_maxx = pb[2];
                pb_maxy = pb[3];
            } else {
                pb_minx = pb_maxx = pxy[0];
                pb_miny = pb_maxy = pxy[1];
                for (i32 k = 0; k < pn; ++k) {
                    pb_minx = std::min(pb_minx, pxy[2 * k]);
                    pb_maxx = std::max(pb_maxx, pxy[2 * k]);
                    pb_miny = std::min(pb_miny, pxy[2 * k + 1]);
                    pb_maxy = std::max(pb_maxy, pxy[2 * k + 1]);
                }
            }

            // Necessary bbox gate (exact for the axis-rect fast path).
            if (pb_minx < L.minx || pb_maxx > L.maxx ||
                pb_miny < L.miny || pb_maxy > L.maxy) {
                continue;
            }

            bool ok;
            if (L.axis_rect) {
                // Layer is an axis-aligned rectangle: piece bbox inside the
                // rectangle is equivalent to the whole piece contour inside
                // (rectangle convex; bbox extrema are piece vertices).
                ok = true;
            } else {
                ok = piece_within_layer(L, pxy, pn);
            }

            if (ok) {
                ++cnt;
                if (collect_ids) {
                    out_ids[static_cast<size_t>(li) * ids_stride + id_pos] = p;
                    ++id_pos;
                }
            }
        }
        out_counts[li] = cnt;
    };

    if (n_threads == 1 || n_layers == 1) {
        for (i32 li = 0; li < n_layers; ++li) process_layer(li);
    } else {
        std::vector<std::thread> pool;
        pool.reserve(n_threads);
        for (i32 t = 0; t < n_threads; ++t) {
            pool.emplace_back([&, t]() {
                for (i32 li = t; li < n_layers; li += n_threads)
                    process_layer(li);
            });
        }
        for (auto& th : pool) th.join();
    }
    return NLS_OK;
}

const char* nls_version(void) { return "fabric-nls-1.0.0-cpp17"; }

}  // extern "C"
