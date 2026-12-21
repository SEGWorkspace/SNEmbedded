/* ProAnaly fallback AUTOSAR Std_Types.h. */
#ifndef STD_TYPES_H
#define STD_TYPES_H
#include "Platform_Types.h"
#include "Compiler.h"
typedef uint8 Std_ReturnType;
typedef struct { uint16 vendorID; uint16 moduleID; uint8 sw_major_version; uint8 sw_minor_version; uint8 sw_patch_version; } Std_VersionInfoType;
#define E_OK     ((Std_ReturnType)0u)
#define E_NOT_OK ((Std_ReturnType)1u)
#define STD_HIGH 1u
#define STD_LOW  0u
#define STD_ON   1u
#define STD_OFF  0u
#endif
