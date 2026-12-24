#pragma once

// Declarations the pinned upstream files lack.
#include <optional>

#ifdef __APPLE__
#define fseeko64 fseeko
#endif
