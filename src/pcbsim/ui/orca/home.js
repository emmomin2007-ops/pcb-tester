// Do OrcaSlicer: resources/web/homepage/js/home.js (AGPL-3.0, ver ORIGEM.md).
// Alterado pelo pcbsim (2026-12-03): sem contas, nuvem, modelos em destaque nem plug-ins;
// os cartões mostram projetos do pcbsim (miniatura da placa, MCU, erros do cobre), com
// os textos escapados; menu de contexto (Abrir, Mudar o nome, Mostrar no Finder, Tirar
// da lista); "Limpar tudo" pede confirmação. As mensagens para a app (SendWXMessage)
// são tratadas por ../ponte.js em vez do C++ do OrcaSlicer.

function OnInit()
{
	//-----Official-----
    TranslatePage();

	SendMsg_GetRecentFile();
	Set_ContextMenu_Event();
}

//------最佳打开文件的右键菜单功能----------
var RightBtnFilePath='';

var MousePosX=0;
var MousePosY=0;
var sImages = {};

function Set_RecentFile_MouseRightBtn_Event()
{
	$(".FileItem").mousedown(
		function(e)
		{
			//FilePath
			RightBtnFilePath=$(this).attr('fpath');

			if(e.which == 3){
				//鼠标点击了右键
				ShowRecnetFileContextMenu();
			}else if(e.which == 2){
				//鼠标点击了中键
			}else if(e.which == 1){
				//鼠标点击了左键
				OnOpenRecentFile( encodeURI(RightBtnFilePath) );
			}
		});

	// ORCA file actions
	$(".FileActions").mousedown(function(e){
		return false; // Block events on empty area & parent
	});

	$(".FileActionsReveal").mousedown(function(e){
		RightBtnFilePath=$(this).attr('fpath');
		if(e.which == 1 && RightBtnFilePath != "")
			OnExploreRecentFile();
		return false; // Block events from parent
	});
	$(".FileActionsRemove").mousedown(function(e){
		RightBtnFilePath=$(this).attr('fpath');
		if(e.which == 1)
			OnDeleteRecentFile();
		return false; // Block events from parent
	});
}

function HandleStudio( pVal )
{
	let strCmd = pVal['command'];

	if (strCmd == "get_recent_projects") {
    ShowRecentFileList(pVal["response"]);
  } else if (strCmd == "studio_clickmenu") {
    let strName = pVal["data"]["menu"];

    GotoMenu(strName);
  }
}

function GotoMenu( strMenu )
{
	let MenuList=$(".BtnItem");
	let nAll=MenuList.length;

	for(let n=0;n<nAll;n++)
	{
		let OneBtn=MenuList[n];

		if( $(OneBtn).attr("menu")==strMenu )
		{
			$(".BtnItem").removeClass("BtnItemSelected");

			$(OneBtn).addClass("BtnItemSelected");

			$("div[board]").hide();
			$("div[board=\'"+strMenu+"\']").show();
		}
	}
}

function EscHtml( s )
{
	return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/*---- pcbsim: etiquetas por cima da miniatura (MCU, erros do cobre, sem firmware) ----*/
function FileTags( OneFile )
{
	let sHtml='';
	for (const t of OneFile['tags'] || [])
		sHtml+='<span class="FileTag '+EscHtml(t.kind || '')+'">'+EscHtml(t.text)+'</span>';
	return sHtml ? '<div class="FileTags">'+sHtml+'</div>' : '';
}

function ShowRecentFileList( pList )
{
	let nTotal=pList.length;

	let strHtml='';
	for(let n=0;n<nTotal;n++)
	{
		let OneFile=pList[n];

		let sPath=OneFile['path'];
		let sImg=OneFile["image"] || sImages[sPath];
		let sTime=OneFile['time'];
		let sName=OneFile['project_name'];
		sImages[sPath] = sImg;

		let isExist  = OneFile['exists'] !== false;
		let btnStyle = isExist ? "ButtonStyleConfirm" : "ButtonStyleDisabled";
		let btnPath  = isExist ? sPath : ""; // blank path will disable btn event

		let TmpHtml='<div class="FileItem'+(isExist ? '' : ' FileMissing')+'"  fpath="'+EscHtml(sPath)+'"  >'+
						'<a class="FileTip" title="'+EscHtml(sPath)+'"></a>'+
						'<div class="FileImg" ><img src="'+EscHtml(sImg)+'" onerror="this.onerror=null;this.src=\'sem-placa.svg\';"  alt=""  />'+FileTags(OneFile)+'</div>'+
						'<div class="FileNamePack"><div class="FileName TextS1">'+EscHtml(sName)+'</div></div>'+
						'<div class="FileDate">'+EscHtml(sTime)+'</div>'+
						'<div class="FileActions">'+
							'<div class="FileActionsReveal '+btnStyle+' ButtonTypeWindow trans" fpath="'+EscHtml(btnPath)+'" data-i18n="show_in_folder">Show in folder</div>'+
							'<div class="FileActionsRemove ButtonStyleAlert ButtonTypeWindow" fpath="'+EscHtml(sPath)+'" data-i18n-title="remove">'+
								'<div class="icon16"></div>'+
							'</div>'+
						'</div>'+
			    	'</div>';

		strHtml+=TmpHtml;
	}

	$("#FileList").html(strHtml);
	TranslatePage();   // translate the data-i18n attributes on the freshly inserted cards

    Set_RecentFile_MouseRightBtn_Event();
	UpdateRecentClearBtnDisplay();
}

/*---- pcbsim: o menu de contexto que o OrcaSlicer tem comentado, de volta ----*/
function ShowRecnetFileContextMenu()
{
	let Menu=$("#recnet_context_menu");
	Menu.show();

	let ContextMenuWidth=Menu.outerWidth();
	let ContextMenuHeight=Menu.outerHeight();

    let DocumentWidth=$(window).width();
	let DocumentHeight=$(window).height();

	let RealX=MousePosX;
	let RealY=MousePosY;

	if( MousePosX + ContextMenuWidth + 24 >DocumentWidth )
		RealX=DocumentWidth-ContextMenuWidth-24;
	if( MousePosY+ContextMenuHeight+24>DocumentHeight )
		RealY=DocumentHeight-ContextMenuHeight-24;

	Menu.css({ top: RealY + "px", left: RealX + "px" });
}

function Set_ContextMenu_Event()
{
	// pcbsim: ligados uma vez só (no original iam sendo acrescentados a cada lista nova)
	$(document).bind("contextmenu",function(e){
		//在这里书写代码，构建个性右键化菜单
		return false;
	});

    $(document).mousemove( function(e){
		MousePosX=e.pageX;
		MousePosY=e.pageY;
	} );

	$(document).mousedown(function (e) {
		if (e.which == 3 && $(e.target).closest(".FileItem").length) return; // o clique que abriu o menu
		if ($(e.target).closest("#recnet_context_menu").length === 0) $("#recnet_context_menu").hide();
	});
	$(document).keydown(function (e) {
		if (e.key === "Escape") $("#recnet_context_menu").hide();
	});
	$("#recnet_context_menu .CT_Item").click(function () {
		$("#recnet_context_menu").hide();
	});
}

/*-------RecentFile MX Message------*/
function SendSimpleCommand(command) {
  var tSend = {};
  tSend['sequence_id'] = Math.round(new Date() / 1000);
  tSend['command'] = command;
  SendWXMessage(JSON.stringify(tSend));
}

function SendMsg_GetRecentFile()
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="get_recent_projects";

	SendWXMessage( JSON.stringify(tSend) );
}

function OnClickNewProject()
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_newproject";

	SendWXMessage( JSON.stringify(tSend) );
}

function OnClickOpenProject()
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_openproject";

	SendWXMessage( JSON.stringify(tSend) );
}

function OnOpenRecentFile( strPath )
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_open_recentfile";
	tSend['data']={};
	tSend['data']['path']=decodeURI(strPath);

	SendWXMessage( JSON.stringify(tSend) );
}

function OnRenameRecentFile( )
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_rename_recentfile";
	tSend['data']={};
	tSend['data']['path']=RightBtnFilePath;

	SendWXMessage( JSON.stringify(tSend) );
}

function OnDeleteRecentFile( )
{
	//Clear in UI
	$("#recnet_context_menu").hide();

	let AllFile=$(".FileItem");
	let nFile=AllFile.length;
	for(let p=0;p<nFile;p++)
	{
		let pp=AllFile[p].getAttribute("fpath");
		if(pp==RightBtnFilePath)
			$(AllFile[p]).remove();
	}

	UpdateRecentClearBtnDisplay();

	//Send Msg to C++
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_delete_recentfile";
	tSend['data']={};
	tSend['data']['path']=RightBtnFilePath;

	SendWXMessage( JSON.stringify(tSend) );
}

function OnDeleteAllRecentFiles()
{
	// pcbsim: pede confirmação primeiro (os ficheiros ficam no disco, mas a lista perde-se)
	PcbsimConfirmar(T("clear_all_confirm", "Remove every project from the list? The files stay on disk."), function () {
		$('#FileList').html('');
		UpdateRecentClearBtnDisplay();

		var tSend={};
		tSend['sequence_id']=Math.round(new Date() / 1000);
		tSend['command']="homepage_delete_all_recentfile";

		SendWXMessage( JSON.stringify(tSend) );
	});
}

function UpdateRecentClearBtnDisplay()
{
    let AllFile=$(".FileItem");
	let nFile=AllFile.length;
	if( nFile>0 )
		$("#RecentClearAllBtn").show();
	else
		$("#RecentClearAllBtn").hide();
}

function OnExploreRecentFile( )
{
	var tSend={};
	tSend['sequence_id']=Math.round(new Date() / 1000);
	tSend['command']="homepage_explore_recentfile";
	tSend['data']={};
	tSend['data']['path']=decodeURI(RightBtnFilePath);

	SendWXMessage( JSON.stringify(tSend) );

	$("#recnet_context_menu").hide();
}
