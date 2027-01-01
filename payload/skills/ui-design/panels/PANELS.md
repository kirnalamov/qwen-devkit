# Панели параметров расчёта

Читать перед созданием или переделкой панели с параметрами. Эталон: `etalon.html` (читать текстом: там токены и структура) и `etalon.png` (картинка).

## Эталон: плотность и поиск из Blender, полные подписи как в Figma
Сверху вниз:
1. Поиск параметра, «Загрузить набор», «Сохранить набор».
2. Название результата: вне разделов.
3. Разделы по смыслу: Модель, Параметры вытеснения, Начальные условия. Сворачиваются.
4. «Расширенные настройки»: свёрнуты.
5. «Запустить расчёт» внизу, не уезжает при прокрутке.

Тёмная тема: фон #303030, раздел #3a3a3a, поле #545454, акцент #4772b3, ошибка #e0645c. Поле 24 px, радиус 4, зазор между полями 2 px, между разделами 4 px. Если у проекта свой стиль, цвета брать из него, а устройство панели оставить.

## Правила
- Подпись слева, прижата вправо к полю, в одну строку и полная. Не влезает: расширить колонку или панель. По буквам и сокращениями не ломать.
- Единица измерения внутри поля справа.
- 2-3 коротких варианта: сегменты. Больше или длинные названия: выпадающий список.
- Частое и важное выше. Частые поля не прятать в свёрнутый раздел.
- Неверное значение: красная рамка, причина под полем, введённое не стирать. Кнопка запуска недоступна и рядом сказано почему.
- Поиск ищет по подписи и раскрывает нужный раздел.
- Проверить на самой длинной подписи и масштабе 150%.

## Как сделать в Qt (это макет, готового кода нет)
- Панель: QWidget в QScrollArea, кнопка запуска под QScrollArea, а не внутри.
- Раздел: QToolButton(checkable, стрелка) и QWidget с QFormLayout; labelAlignment = Qt.AlignRight.
- Сегменты: QPushButton(checkable) в QButtonGroup с exclusive, spacing 1.
- Число с единицей: QDoubleSpinBox с setSuffix(" мкм²"), кнопки убрать (NoButtons). Локаль для запятой: setLocale.
- Ошибка: динамическое свойство (bad="true") и селектор в QSS, после смены style().unpolish/polish. QDoubleSpinBox не даст ввести значение вне диапазона, поэтому диапазон ставить шире, а проверять самому.
- Набор настроек: словарь «имя виджета: значение» в JSON.

## Откуда что взято (картинка styles.png)
Три панели нарисованы нами «в духе» программ, это не снимки и не точные копии.
- Blender: плотно, подписи справа, разделы-блоки, поиск, вкладки слева. Берём за основу.
- Photoshop: вкладки сверху, наборы настроек. Берём только наборы.
- Figma: светлая, подписи над полями, по два поля в ряд, полные названия. Берём полные названия.

## Примеры для справки (интернет нужен человеку, агенту ссылки не открывать)
Прочитаны: 1, 2, 7, 9, 10, 18, 27-29. Остальные только найдены поиском, содержимое не проверено.

1. GeoDict, относительная проницаемость: вкладки по смыслу, имя результата над ними — https://geodict-userguide.math2market.de/2026/satudict_relativepermeability_options.html
2. GeoDict, SatuDict: сохранить, загрузить, сбросить настройки — https://geodict-userguide.math2market.de/2025/satudict_gui.html
3. GeoDict, параметры Дарси — https://geodict-userguide.math2market.de/2026/flowdict_darcy_options.html
4. GeoDict, FlowDict GeoApp — https://geodict-userguide.math2market.de/2025/flowdict_geoapp.html
5. SIMULIA DigitalROCK — https://www.3ds.com/products/simulia/digitalrock.md
6. Avizo, руководство — https://assets.thermofisher.com/TFS-Assets/MSD/Product-Guides/user-guide-avizo-software.pdf
7. ParaView: поиск, «расширенные», Apply и Reset — https://docs.paraview.org/en/latest/ReferenceManual/propertiesPanel.html
8. COMSOL, окно настроек — https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_environment.18.23.html
9. COMSOL: значение в поле можно ввести с любой подходящей единицей — https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_modeling.19.092.html
10. Fluent: дерево этапов слева, страница настроек рядом — https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/flu_ug/flu_ug_sec_gui_components.html
11. Fluent, общие настройки — https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/flu_ug/flu_ug_general_task_page.html
12. Fluent, модели — https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/flu_ug/flu_ug_models_task_page.html
13. Ansys DEM, параметры расчёта — https://ansyshelp.ansys.com/public/Views/Secured/corp/v271/en/dem_ug/set-simulation-parameters.html
14. Ansys Freeflow, интерфейс — https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/Freeflow_User/understand-the-user-interface.html
15. SimScale, постановка задачи — https://www.simscale.com/docs/simulation-setup/
16. STAR-CCM+, физика и решатели — https://support.sw.siemens.com/en-US/okba/KB000032340_EN_US/A-new-users-guide-to-Simcenter-STAR-CCM-simulation-Part-4/5-Physics-setup-and-Solvers/index.html
17. Abaqus/CAE, окна и диалоги — https://docs.software.vt.edu/abaqusv2025/English/SIMACAECAERefMap/simacae-m-Int-sb.htm
18. Onshape: неверное выражение даёт красную рамку и блокирует подтверждение — https://cad.onshape.com/help/Content/dialogs.htm
19. SolidWorks PropertyManager — https://help.solidworks.com/2022/english/SolidWorks/sldworks/r_pm_overview.htm
20. SolidWorks, гайд по интерфейсу — https://www.solidworks.com/sw/docs/SOLIDWORKS-2017-Certified-Gold-Product-User-Interface-Style-Guide-Revision_1.0_Final.pdf
21. Autodesk, инспектор свойств — https://help.autodesk.com/cloudhelp/2021/ENU/OARX-DevGuide/files/GUID-69576CC6-202E-427C-9D17-CDAC6D9CA148.htm
22. Autodesk, палитра свойств — https://help.autodesk.com/cloudhelp/2021/ENU/OARX-DevGuide/files/GUID-552BF8C8-024B-435E-896D-249FEB32319C.htm
23. Blender, редактор свойств — https://docs.blender.org/manual/en/5.0/editors/properties_editor.html
24. Simulink, Property Inspector — https://www.mathworks.com/help/simulink/slref/propertyinspector.html
25. PrusaSlicer, режимы — https://help.prusa3d.com/article/simple-advanced-expert-modes_1765
26. PrusaSlicer, поиск настроек — https://help.prusa3d.com/article/search-function_196752
27. Unity: 2-5 полей под заголовком, большие группы сворачивать, частое не прятать — https://unityeditordesignsystem.unity.com/patterns/content-organization
28. IBM Carbon, числовое поле — https://carbondesignsystem.com/components/number-input/style/
29. SAP Fiori, показ единиц — https://www.sap.com/design-system/fiori-design-web/v1-148/foundations/best-practices/ui-elements/formatting/units-of-measurement
30. ServiceTitan, числовое поле — https://anvil.servicetitan.com/docs/web/components/number-field/design
