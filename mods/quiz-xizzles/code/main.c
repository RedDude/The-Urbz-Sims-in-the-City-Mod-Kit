/* Quiz Xizzles: while Create-an-Urb asks its questions, the space under the answers says what the highlighted
   answer's Xizzle does (the game's own My Xizzles text).

   The game (docs/systems.md "The Create-an-Urb questions"): quiz_draw writes a question on the text layer and
   Up / Down only move the highlight. We draw after both. Which Xizzle an answer gives is read from the game's
   own tables, as its code does when the questions end. */
#include "game.h"
#include "mod.h"

#define quiz_draw      GAME_FN(ADDR_quiz_draw, void (*)(void))
#define sprite_palette GAME_FN(ADDR_sprite_palette, void (*)(void *sprite, int row))
#define layer_fill     GAME_FN(ADDR_layer_fill, void (*)(int layer, int x, int y, int w, int h, int entry))
#define text_font      GAME_FN(ADDR_text_font, void (*)(int font, int colour, int bg))
#define text_width     GAME_FN(ADDR_text_width, int (*)(const char *))
#define text_draw      GAME_FN(ADDR_text_draw, int (*)(int tiles, int x, int y, const char *s, int align))
#define cur_screen     GAME_VAR(ADDR_cur_screen, u32)
#define quiz_question  GAME_VAR(ADDR_quiz_question, u32)

#define quiz_row()     GAME_VAR(ADDR_screen_block + cur_screen * 0x8C + 0x78, u32)   /* the highlighted answer */
#define NO_ANSWER      0x2077
#define XIZZLE_TEXT    1177      /* string of Xizzle 0's description; the others follow */
#define NEMESIS        8         /* its text needs five lines here */

/* The space between the 4th answer and the bottom of the panel: x 95-162, y 157-190. */
#define BOX_X     128
#define BOX_Y     157
#define BOX_H     34
#define BOX_W     68
#define LINE_H    11
#define MAX_LINES 3
#define TILES     0x110          /* free text tiles: the question ends below, the first answer starts at 0x15F */

/* 'XIZQ' then what was last drawn (tests find it with the magic). */
struct {
    u32 magic;
    u8 question, row, xizzle, lines;
    u32 draws, end_tile;
    char text[MAX_LINES][32];
} quiz_xizzles = { 0x515A4958, 0xFF, 0xFF, 0xFF };

/* Greedy word wrap into quiz_xizzles.text; returns the number of lines. */
static int wrap(const char *s)
{
    int n = 0, len = 0;
    char *line = quiz_xizzles.text[0];
    while (*s) {
        int start = len, k = len;
        if (k)
            line[k++] = ' ';
        const char *w = s;
        while (*w && *w != ' ' && *w != '\n' && k < 31)
            line[k++] = *w++;
        line[k] = 0;
        if (start && text_width(line) > BOX_W) {     /* the word goes on the next line */
            line[start] = 0;
            if (++n == MAX_LINES)
                return n;
            line = quiz_xizzles.text[n];
            len = 0;
            continue;
        }
        len = k;
        s = w;
        while (*s == ' ' || *s == '\n')
            s++;
    }
    return len ? n + 1 : n;
}

static void show(void)
{
    int q = quiz_question, row = quiz_row();
    if (q > 5)
        return;
    if (row < 0 || row > 3 || GAME_VAR(ADDR_quiz_table + q * 20 + row * 4, u32) == NO_ANSWER)
        row = 0;
    int x = q ? (int)GAME_VAR(ADDR_quiz_xizzle_table + (q - 1) * 16 + row * 4, u32) : 20 + row;

    layer_fill(0, 7, 19, 18, 5, 0);                  /* our rows only: x 56-199, y 152-191 */
    text_font(3, 2, -1);                             /* the answers' font and colour */
    int n = wrap(x == NEMESIS ? "Everyone +6, one Sim drops to -100" : text_get(XIZZLE_TEXT + x));
    int y = BOX_Y + (BOX_H - (n * LINE_H - 1)) / 2, tile = TILES;
    for (int i = 0; i < n; i++)
        tile = text_draw(tile, BOX_X, y + i * LINE_H, quiz_xizzles.text[i], 1);

    quiz_xizzles.question = q;
    quiz_xizzles.row = row;
    quiz_xizzles.xizzle = x;
    quiz_xizzles.lines = n;
    quiz_xizzles.end_tile = tile;
    quiz_xizzles.draws++;
}

void qx_draw(void)
{
    quiz_draw();
    show();
}

void qx_cursor(void *sprite, int row)
{
    sprite_palette(sprite, row);
    if (quiz_row() != quiz_xizzles.row)
        show();
}
