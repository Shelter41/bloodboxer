; Test-only 64 KiB reset ROM. Enter the same long-mode register state that
; Bloodboxer sets through KVM. No firmware or QEMU Linux loader prepares RAM.
bits 16
start:
    cli
    mov al, 2
    out 0x92, al
    ; Route legacy PIC interrupts to the BSP before the kernel takes over.
    mov dword [dword 0xfee000f0], 0x1ff
    mov dword [dword 0xfee00350], 0x700
    mov dword [dword 0xfee00360], 0x400
    lgdt [cs:descriptor]
    mov eax, 1 << 5
    mov cr4, eax
    mov eax, ROOT
    mov cr3, eax
    mov ecx, 0xc0000080
    rdmsr
    or eax, 1 << 8
    wrmsr
    mov eax, 0x80000011
    mov cr0, eax
    jmp dword 8:(0xf0000 + enter64)

descriptor:
    dw LIMIT
    dd GDT

bits 64
enter64:
    mov ax, 16
    mov ds, ax
    mov es, ax
    mov ss, ax
    mov fs, ax
    mov gs, ax
    mov esi, PARAMS
    mov eax, ENTRY
    jmp rax

bits 16
times 0xfff0 - ($-$$) db 0
    jmp 0xf000:start
times 0x10000 - ($-$$) db 0
