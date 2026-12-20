/* Memory map with one MPU partition per ASIL level */
MEMORY
{
  FLASH (rx)       : ORIGIN = 0x08000000, LENGTH = 512K
  RAM_ASIL_D (rwx) : ORIGIN = 0x20000000, LENGTH = 16K
  RAM_ASIL_B (rwx) : ORIGIN = 0x20004000, LENGTH = 16K
  RAM_QM (rwx)     : ORIGIN = 0x20008000, LENGTH = 32K
}
SECTIONS
{
  .text : { *(.text*) } > FLASH
  .asil_d_bss (NOLOAD) : { *brake*.o(.bss*) } > RAM_ASIL_D
  .bss (NOLOAD) : { *(.bss*) } > RAM_QM
}
