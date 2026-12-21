/* 位置无关扁平镜像；链接后由 build_payload 追加到 PE 新节并应用 HIGHLOW 重定位。 */
ENTRY(host_boot_entry)
SECTIONS
{
  . = 0x1000;
  .text : { *(.text) *(.text.*) }
  .rdata : { *(.rdata) *(.rdata.*) *(.rodata) *(.rodata.*) }
  .data : { *(.data) *(.data.*) }
  .bss : { *(.bss) *(.bss.*) *(COMMON) }
  /DISCARD/ : { *(.rdata$zzz) *(.comment) *(.note*) *(.idata*) }
}
