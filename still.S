/* riftctl's own routine in a running game: it takes the place of the game's
 * video interrupt handler, runs that one, and calls the WiiRD debugger itself
 * once the game has shown no new picture for a second. RiftWii's debugger is
 * called as the game hands over a picture, so in a game that hangs nothing
 * would answer the PC any more.
 *
 * game.py puts it at 0x80002F00, the unused end of the cheat list's room, and
 * has these words as STILL. To make them again: riftctl/still.sh
 *
 * handler(interrupt, context), as the SDK calls it: interrupts are off. */
    .set LAST_CALL, 0x80002778      /* the debugger writes its caller here at each call */
    .set DEBUGGER, 0x800018A8
    .set DEBUGGER_START, 0x80001800
    .set DEBUGGER_BYTES, 0x10C0
    .set CONTEXT_SRR0, 0x198
    .set PATIENCE, 60               /* video interrupts: a second */

    .long 0x5243544C                /* "RCTL": in place */
count:  .long 0                     /* video interrupts since the last new picture */
where:  .long 0                     /* what the game was running at the last one */
game:   .long 0                     /* the game's own handler */

    stwu 1, -0x20(1)
    mflr 0
    stw 0, 0x24(1)
    stw 31, 0x1C(1)
    stw 30, 0x18(1)
    mr 30, 4
    bl 1f
1:  mflr 31
    lwz 12, game - 1b(31)
    mtctr 12
    bctrl
    lwz 6, CONTEXT_SRR0(30)
    stw 6, where - 1b(31)
    lis 5, LAST_CALL@ha
    lwz 0, LAST_CALL@l(5)
    cmpwi 0, 0
    bne 2f
    /* Inside the debugger, in a game that calls it with interrupts on. */
    lis 7, DEBUGGER_START@ha
    addi 7, 7, DEBUGGER_START@l
    sub 7, 6, 7
    cmplwi 7, DEBUGGER_BYTES
    blt 2f
    lwz 3, count - 1b(31)
    addi 3, 3, 1
    stw 3, count - 1b(31)
    cmpwi 3, PATIENCE
    blt 3f
    mr 3, 6                         /* for a crash record made in there: R03 */
    lis 12, DEBUGGER@ha
    addi 12, 12, DEBUGGER@l
    mtctr 12
    bctrl
    lwz 3, count - 1b(31)
    b 4f
2:  li 3, 0
4:  stw 3, count - 1b(31)
    li 0, 0
    lis 5, LAST_CALL@ha
    stw 0, LAST_CALL@l(5)
3:  lwz 0, 0x24(1)
    lwz 31, 0x1C(1)
    lwz 30, 0x18(1)
    mtlr 0
    addi 1, 1, 0x20
    blr
