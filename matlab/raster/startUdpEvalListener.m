function listener = startUdpEvalListener(localPort)
%STARTUDPEVALLISTENER Authenticated local MATLAB UDP evaluator.
% Commands are TOKEN <MATLAB code>, TOKEN NOWAIT <MATLAB code>, or
% TOKEN TAIL <number-of-lines>. TOKEN GRAB queues hSI.startGrab.
% NOWAIT and GRAB queue execution on the MATLAB desktop command queue and
% send no reply. Acquisition does not run inside the polling timer/evalc.
% The token is written to C:\temp\mlkey.txt. Command-window output is
% captured in C:\temp\matlab_command_window.log while the listener runs.

if nargin ~= 1 || ~isscalar(localPort) || localPort < 1 || localPort > 65535
    error('localPort must be an integer in the range 1..65535.');
end
localPort = round(localPort);
keyDir = 'C:\temp';
if exist(keyDir,'dir') ~= 7, mkdir(keyDir); end
keyFile = fullfile(keyDir,'mlkey.txt');
keyFID = fopen(keyFile,'w');
if keyFID < 0, error('Could not write listener key file: %s',keyFile); end
cleanupKey = onCleanup(@()fclose(keyFID));
token = lower(char(java.util.UUID.randomUUID().toString()));
token = token(1:12);
fprintf(keyFID,'%s\n',token);
clear cleanupKey;

previousDiaryState = get(0,'Diary');
previousDiaryFile = get(0,'DiaryFile');
diaryFile = fullfile(keyDir,'matlab_command_window.log');
diary(diaryFile);

% Bind only to loopback. This evaluator executes arbitrary MATLAB code and is
% intentionally not reachable from the laboratory network.
loopback = java.net.InetAddress.getByName('127.0.0.1');
socket = java.net.DatagramSocket(localPort,loopback);
socket.setSoTimeout(1);
timerObj = timer('ExecutionMode','fixedSpacing','Period',0.01, ...
    'BusyMode','drop','TimerFcn',@pollSocket,'ErrorFcn',@timerError);
listener = struct('port',localPort,'token',token,'socket',socket, ...
    'timer',timerObj,'stop',@stopListener, ...
    'isRunning',@()strcmp(timerObj.Running,'on'), ...
    'keyFile',keyFile,'diaryFile',diaryFile);
fprintf(1,'UDP MATLAB evaluator listening on port %d\n',localPort);
fprintf(1,'Authorization token: %s\n',token);
fprintf(1,'Command format: TOKEN <MATLAB code> or TOKEN TAIL <lines>\n');
fprintf(1,'                 TOKEN NOWAIT <MATLAB code>\n');
fprintf(1,'                 TOKEN GRAB (queued, no reply)\n');
start(timerObj);

    function pollSocket(~,~)
        for n = 1:32
            bytes = zeros(65535,1,'uint8');
            packet = java.net.DatagramPacket(bytes,numel(bytes));
            try
                socket.receive(packet);
            catch ME
                if isempty(strfind(char(ME.message),'timed out')) %#ok<STREMP>
                    warning('startUdpEvalListener:Receive',ME.message);
                end
                return;
            end
            received = typecast(packet.getData(),'uint8');
            received = received(1:packet.getLength());
            command = native2unicode(received(:)','UTF-8');
            reply = execute(command);
            if ~isempty(reply)
                sendReply(packet.getAddress(),packet.getPort(),reply);
            end
        end
    end

    function reply = execute(command)
        command = strtrim(command);
        separator = regexp(command,'\s+','once');
        if isempty(separator)
            reply = 'ERROR missing token and MATLAB code'; return;
        end
        if ~strcmp(command(1:separator-1),token)
            reply = 'ERROR unauthorized'; return;
        end
        code = strtrim(command(separator+1:end));
        if strcmpi(code,'GRAB')
            executeNowait(['assert(strcmpi(hSI.acqState,''idle''),' ...
                '''ScanImage must be idle before Grab.''); ' ...
                'global photoStimVolumeController; ' ...
                'if ~isempty(photoStimVolumeController) && isvalid(photoStimVolumeController), ' ...
                'assert(~photoStimVolumeController.armed,''Stop raster stimulation before starting a new Grab.''); ' ...
                'photoStimVolumeController.resetVolumeCounter(); end; hSI.startGrab;']);
            reply = '';
            return;
        end
        nowait = regexp(code,'^NOWAIT\s+(.+)$','tokens','once','ignorecase');
        if ~isempty(nowait)
            executeNowait(strtrim(nowait{1}));
            reply = '';
            return;
        end
        tailMatch = regexp(code,'^TAIL\s+(\d+)$','tokens','once','ignorecase');
        if ~isempty(tailMatch)
            nLines = min(5000,max(1,str2double(tailMatch{1})));
            reply = tailCommandWindow(nLines,diaryFile); return;
        end
        if isempty(code)
            reply = 'ERROR empty MATLAB code'; return;
        end
        try
            % Do not request a second output from evalin. Commands such as
            % hSI.startGrab and disp(...) are valid no-output commands.
            captured = evalc('evalin(''base'',code);');
            if isempty(strtrim(captured)), captured = '<no output>'; end
            reply = ['OK ' captured];
        catch ME
            reply = ['ERROR ' ME.getReport('basic','hyperlinks','off')];
        end
    end

    function executeNowait(code)
        % R2019b desktop service: enqueue exactly once, then return to the
        % polling callback. No evalc, extra timer, or acquisition result wait.
        % This Java service is undocumented; fail rather than falling back
        % to running acquisition from inside a timer callback.
        try
            assert(usejava('desktop'), ...
                'Queued NOWAIT commands require the MATLAB desktop.');
            javaMethod('consoleEval','com.mathworks.mlservices.MLExecuteServices',code);
        catch ME
            warning('startUdpEvalListener:NowaitEval','%s', ...
                ME.getReport('basic','hyperlinks','off'));
        end
    end

    function sendReply(address,port,reply)
        bytes = unicode2native(reply,'UTF-8');
        socket.send(java.net.DatagramPacket(bytes,numel(bytes),address,port));
    end

    function stopListener()
        if ~isempty(timerObj) && isvalid(timerObj)
            stop(timerObj); delete(timerObj);
        end
        if ~isempty(socket) && ~socket.isClosed(), socket.close(); end
        diary off;
        if strcmpi(previousDiaryState,'on') && ~isempty(previousDiaryFile)
            diary(previousDiaryFile);
        end
        fprintf(1,'UDP MATLAB evaluator stopped.\n');
    end

    function timerError(~,event)
        warning('startUdpEvalListener:Timer',event.Data.Message);
    end
end

function reply = tailCommandWindow(nLines,diaryFile)
try
    if exist(diaryFile,'file') ~= 2
        reply = 'OK <diary is empty>'; return;
    end
    lines = regexp(fileread(diaryFile),'\r\n|\n|\r','split');
    first = max(1,numel(lines)-nLines+1);
    excerpt = strjoin(lines(first:end),sprintf('\n'));
    maxReplyChars = 60000;
    if numel(excerpt) > maxReplyChars
        excerpt = ['[tail truncated to fit UDP reply]\n' excerpt(end-maxReplyChars+1:end)];
    end
    reply = ['OK ' excerpt];
catch ME
    reply = ['ERROR tail failed: ' ME.message];
end
end
