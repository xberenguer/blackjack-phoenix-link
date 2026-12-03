"""Add the final Settings entry to the dual-only Phoenix UI."""

import re


def transform(source: str) -> str:
    def edit(before, after, expected=1):
        nonlocal source
        if source.count(before) != expected:
            raise ValueError(f"Phoenix Link dual boot: expected {expected} {before!r} anchors")
        source = source.replace(before, after)

    edit('#include "dual_assets.h"\n', '#include "dual_assets.h"\n#include "boot_preference.h"\n')
    edit("Paylines,Settings};", "Paylines,Settings,DualBoot};")
    edit('case View::Settings:return "settings";',
         'case View::Settings:return "settings";case View::DualBoot:return "dual-boot";')

    original = re.findall(r"(?m)^void drawSettings\(\)\{[^\n]+\}$", source)
    if len(original) != 1:
        raise ValueError("Phoenix Link dual boot: Settings renderer changed")
    edit(original[0], '''unsigned dualBootItem = 0;
unsigned dualBootSaved = 0;
int settingsCount(){return boot_preference::available()?5:4;}
void drawSettings(){
 panel("SETTINGS");
 const std::string limit=std::string("HIGH LIMIT: ")+(highLimit146?"ON":"OFF");
 const char* items[]={"SOUND","DISPLAY",limit.c_str(),"DUAL BOOT"};
 const int count=settingsCount();
 for(int i=0;i<count;++i){
  const int y=42+i*14;
  if(settingsItem==i)fill(28,y-1,184,13,0x2a86);
  text(i==count-1?"BACK TO MENU":items[i],36,y,10,settingsItem==i?BRIGHT:WHITE);
 }
 text(*statusLine?statusLine:"GREY NEXT   BLUE SELECT",120,121,6,BRIGHT,1);
}
void drawDualBoot(){
 panel("DUAL BOOT");
 const char* choices[]={"SELECT ON BOOT","START BLACKJACK","START PHOENIX LINK","BACK"};
 for(unsigned i=0;i<4;++i){
  const int y=43+int(i)*17;
  if(dualBootItem==i)fill(23,y-1,194,13,0x2a86);
  text(choices[i],31,y,10,dualBootItem==i?BRIGHT:WHITE);
  if(dualBootSaved==i)text("ACTIVE",194,y+2,6,BRIGHT,1);
 }
 text(*statusLine?statusLine:"GREY NEXT   BLUE SAVE",120,121,6,BRIGHT,1);
}
void selectDualBoot(){
 if(dualBootItem==3){view=View::Settings;statusLine[0]=0;return;}
 if(dualBootItem==dualBootSaved){snprintf(statusLine,sizeof statusLine,"ALREADY SELECTED");return;}
 if(boot_preference::setSelection(boot_preference::Mode(dualBootItem))){
  dualBootSaved=dualBootItem;
  snprintf(statusLine,sizeof statusLine,"SAVED. RESTART TO APPLY");
 }else snprintf(statusLine,sizeof statusLine,"COULD NOT SAVE");
}''')

    edit("else if(view==View::Settings)drawSettings();",
         "else if(view==View::Settings)drawSettings();else if(view==View::DualBoot)drawDualBoot();", 2)
    edit("else if(settingsItem==2){changeHighLimit146();}else{menuItem=10;view=View::Menu;}}else if(view==View::Paylines)",
         """else if(settingsItem==2){changeHighLimit146();}
 else if(settingsItem==3&&boot_preference::available()){
  dualBootItem=dualBootSaved=unsigned(boot_preference::selection());
  view=View::DualBoot;statusLine[0]=0;
 }else{menuItem=10;view=View::Menu;}}
else if(view==View::DualBoot)selectDualBoot();else if(view==View::Paylines)""")
    edit("else if(view==View::Settings)settingsItem=(settingsItem+1)%4;",
         "else if(view==View::Settings)settingsItem=(settingsItem+1)%settingsCount();"
         "else if(view==View::DualBoot){dualBootItem=(dualBootItem+1)%4;statusLine[0]=0;}")
    edit(" }else if(view==View::Settings){menuItem=10;view=View::Menu;statusLine[0]=0;}",
         " }else if(view==View::DualBoot){view=View::Settings;statusLine[0]=0;}"
         "else if(view==View::Settings){menuItem=10;view=View::Menu;statusLine[0]=0;}")
    return source
